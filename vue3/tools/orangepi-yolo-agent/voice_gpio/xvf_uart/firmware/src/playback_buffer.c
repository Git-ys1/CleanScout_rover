#include "playback_buffer.h"

#ifdef XVF_XCORE_LOCK
#include <xcore/lock.h>
static lock_t cursor_lock;
#define ACQUIRE_CURSOR() lock_acquire(cursor_lock)
#define RELEASE_CURSOR() lock_release(cursor_lock)
#else
#define ACQUIRE_CURSOR() ((void)0)
#define RELEASE_CURSOR() ((void)0)
#endif

int xvf_playback_init(void)
{
#ifdef XVF_XCORE_LOCK
    cursor_lock = lock_alloc();
    return cursor_lock != 0;
#else
    return 1;
#endif
}

enum {
    BUFFER_SIZE = 4096,
    BUFFER_MASK = BUFFER_SIZE - 1,
    PACKET_SAMPLES = 128,
};

static int16_t audio[BUFFER_SIZE];
/* Separate tile-1 threads produce and consume this ring. Publish a write
 * cursor only after copying every sample of the packet. xcore has no cache. */
static volatile uint32_t head;
static volatile uint32_t tail;
static volatile unsigned playing;
static volatile unsigned ended;
static volatile unsigned fault;
static uint16_t sequence;

static const uint16_t ima_step[] = {
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37,
    41, 45, 50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157,
    173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449, 494, 544,
    598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707,
    1878, 2066, 2272, 2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871,
    5358, 5894, 6484, 7132, 7845, 8630, 9493, 10442, 11487, 12635,
    13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767
};
static const int8_t ima_index[] = {-1, -1, -1, -1, 2, 4, 6, 8};

static int clamp(int value, int minimum, int maximum)
{
    if (value < minimum)
        return minimum;
    if (value > maximum)
        return maximum;
    return value;
}

static uint16_t le16(const uint8_t pair[])
{
    return (uint16_t)(pair[0] | ((uint16_t)pair[1] << 8));
}

static void put16(uint8_t pair[], uint16_t value)
{
    pair[0] = value & 0xff;
    pair[1] = value >> 8;
}

static void append_packet(const uint8_t packet[])
{
    uint32_t start = head;
    int index = packet[5];
    if (ended || le16(&packet[1]) != sequence || index > 88 ||
        start - tail > BUFFER_SIZE - PACKET_SAMPLES) {
        fault = 1;
        return;
    }
    int sample = (int16_t)le16(&packet[3]);
    for (unsigned offset = 0; offset < PACKET_SAMPLES; ++offset) {
        unsigned byte = packet[6 + offset / 2];
        unsigned nibble = (offset & 1u) ? byte & 15u : byte >> 4;
        unsigned step = ima_step[index];
        unsigned delta = step >> 3;
        if (nibble & 4u)
            delta += step;
        if (nibble & 2u)
            delta += step >> 1;
        if (nibble & 1u)
            delta += step >> 2;
        sample = clamp(sample + ((nibble & 8u) ? -(int)delta : (int)delta), -32768, 32767);
        index = clamp(index + ima_index[nibble & 7u], 0, 88);
        audio[(start + offset) & BUFFER_MASK] = (int16_t)sample;
    }
    head = start + PACKET_SAMPLES;
    ++sequence;
}

void xvf_playback_command(const uint8_t packet[], unsigned size)
{
    if (size == XVF_PLAYBACK_PACKET_BYTES && packet[0] == XVF_PLAYBACK_DATA) {
        append_packet(packet);
        return;
    }
    if (size != 1) {
        fault = 1;
        return;
    }
    ACQUIRE_CURSOR();
    switch (packet[0]) {
    case XVF_PLAYBACK_START:
        if (!playing && !ended && !fault && head != tail)
            playing = 1;
        else
            fault = 1;
        break;
    case XVF_PLAYBACK_ABORT:
        playing = 0;
        tail = head;
        ended = 0;
        fault = 0;
        sequence = 0;
        break;
    case XVF_PLAYBACK_EOF:
        ended = 1;
        break;
    default:
        fault = 1;
        break;
    }
    RELEASE_CURSOR();
}

void xvf_playback_status(uint8_t reply[XVF_PLAYBACK_STATUS_BYTES])
{
    ACQUIRE_CURSOR();
    uint32_t queued = head - tail;
    reply[0] = XVF_PLAYBACK_MAGIC;
    reply[1] = (playing ? XVF_PLAYBACK_PLAYING : 0) |
               (ended ? XVF_PLAYBACK_EOF_APPLIED : 0) |
               (fault ? XVF_PLAYBACK_FAULT : 0);
    put16(&reply[2], BUFFER_SIZE - queued);
    put16(&reply[4], queued);
    put16(&reply[6], sequence);
    RELEASE_CURSOR();
}

int32_t xvf_playback_next_sample(void)
{
    int32_t sample = 0;
    ACQUIRE_CURSOR();
    if (playing) {
        uint32_t next = tail;
        if (next == head) {
            playing = 0;
            if (!ended)
                fault = 1;
        } else {
            sample = audio[next & BUFFER_MASK];
            tail = next + 1;
        }
    }
    RELEASE_CURSOR();
    return sample * 65536;
}

#include "xvf_pcm_frame.h"

#include <stddef.h>
#include <string.h>

static void write_le32(uint8_t *out, uint32_t value)
{
    out[0] = (uint8_t)value;
    out[1] = (uint8_t)(value >> 8);
    out[2] = (uint8_t)(value >> 16);
    out[3] = (uint8_t)(value >> 24);
}

static uint32_t crc32(const uint8_t *data, size_t length)
{
    uint32_t value = UINT32_MAX;
    for (size_t i = 0; i < length; ++i) {
        value ^= data[i];
        for (unsigned bit = 0; bit < 8; ++bit)
            value = (value >> 1) ^ (0xedb88320u & (0u - (value & 1u)));
    }
    return value ^ UINT32_MAX;
}

void xvf_pcm_mix(const int32_t channels[XVF_MIC_CHANNELS * XVF_PCM_FRAME_SAMPLES],
                 int16_t mono[XVF_PCM_FRAME_SAMPLES])
{
    for (size_t sample = 0; sample < XVF_PCM_FRAME_SAMPLES; ++sample) {
        int64_t sum = 0;
        for (size_t channel = 0; channel < XVF_MIC_CHANNELS; ++channel)
            sum += channels[channel * XVF_PCM_FRAME_SAMPLES + sample];
        mono[sample] = (int16_t)(sum / (XVF_MIC_CHANNELS * 65536));
    }
}

void xvf_pcm_pack(uint8_t frame[XVF_PCM_FRAME_BYTES], uint32_t sequence,
                  const int16_t samples[XVF_PCM_FRAME_SAMPLES])
{
    memcpy(frame, "XPCM", 4);
    write_le32(frame + 4, sequence);
    uint8_t *payload = frame + 8;
    for (size_t i = 0; i < XVF_PCM_FRAME_SAMPLES; ++i) {
        uint16_t sample = (uint16_t)samples[i];
        payload[2 * i] = (uint8_t)sample;
        payload[2 * i + 1] = (uint8_t)(sample >> 8);
    }
    const size_t crc_offset = XVF_PCM_FRAME_BYTES - 4;
    write_le32(frame + crc_offset, crc32(frame + 4, crc_offset - 4));
}

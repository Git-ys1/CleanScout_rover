#include <platform.h>
#include <xs1.h>
#include <i2c.h>
#include <i2s.h>
#include "playback_buffer.h"

enum {
    CODEC_RESET_N = 1u << 1,
    MIC_MUTE = 1u << 2,
    AMPLIFIER_OFF = 1u << 3,
    MCLK_TO_BCLK = 8,
    DAC_FRAMES_PER_SAMPLE = 3,
};

on tile[1]: out buffered port:32 p_dac_data[1] = {PORT_DAC_DATA};
on tile[1]: out buffered port:32 p_dac_lrclk = PORT_DAC_LRCLK;
on tile[1]: out port p_dac_bclk = PORT_DAC_BCLK;
on tile[1]: in port p_dac_mclk = PORT_DAC_MCLK;
on tile[1]: clock dac_bclk = XS1_CLKBLK_2;

static void relay_packet(chanend packets, unsigned size,
                         const uint8_t write_data[XVF_PLAYBACK_PACKET_BYTES],
                         uint8_t result[XVF_PLAYBACK_STATUS_BYTES])
{
    packets <: size;
    for (unsigned i = 0; i < size; ++i)
        packets <: (unsigned)write_data[i];
    for (unsigned i = 0; i < XVF_PLAYBACK_STATUS_BYTES; ++i) {
        unsigned value;
        packets :> value;
        result[i] = value;
    }
}

void xvf_playback_bus(chanend mic_ready, chanend packets, port board,
                      server interface i2c_slave_callback_if i2c)
{
    timer board_timer;
    unsigned tick;
    unsigned in_use = 0;
    unsigned reading = 0;
    unsigned written = 0;
    unsigned read_offset = 0;
    uint8_t incoming[XVF_PLAYBACK_PACKET_BYTES];
    uint8_t status[XVF_PLAYBACK_STATUS_BYTES];
    uint8_t result[XVF_PLAYBACK_STATUS_BYTES];

    // Hold the amplifier off and pulse the codec reset before the startup LED.
    board <: AMPLIFIER_OFF;
    board_timer :> tick;
    board_timer when timerafter(tick + XS1_TIMER_MHZ * 500) :> tick;
    board <: CODEC_RESET_N | AMPLIFIER_OFF | MIC_MUTE;
    board_timer when timerafter(tick + XS1_TIMER_MHZ * 250000) :> tick;
    board <: CODEC_RESET_N | AMPLIFIER_OFF;
    mic_ready <: 1u;
    tick += XS1_TIMER_MHZ * 100000;

    while (1) {
        select {
        case i2c.ack_read_request() -> i2c_slave_ack_t response:
            relay_packet(packets, 0, incoming, status);
            reading = 1;
            read_offset = 0;
            response = I2C_SLAVE_ACK;
            break;
        case i2c.ack_write_request() -> i2c_slave_ack_t response:
            reading = 0;
            written = 0;
            response = I2C_SLAVE_ACK;
            break;
        case i2c.master_requires_data() -> uint8_t value:
            value = (read_offset < XVF_PLAYBACK_STATUS_BYTES) ? status[read_offset++] : 0xff;
            break;
        case i2c.master_sent_data(uint8_t byte) -> i2c_slave_ack_t response:
            if (written < XVF_PLAYBACK_PACKET_BYTES) {
                incoming[written++] = byte;
                response = I2C_SLAVE_ACK;
            } else {
                response = I2C_SLAVE_NACK;
            }
            break;
        case i2c.stop_bit():
            if (!reading && written) {
                relay_packet(packets, written, incoming, result);
                if (written == 1 && incoming[0] == XVF_PLAYBACK_ABORT) {
                    board <: CODEC_RESET_N | AMPLIFIER_OFF;
                    in_use = 0;
                } else if (written == 1 && incoming[0] == XVF_PLAYBACK_START &&
                           (result[1] & XVF_PLAYBACK_PLAYING)) {
                    board <: CODEC_RESET_N;
                    in_use = 1;
                    board_timer :> tick;
                    tick += XS1_TIMER_MHZ * 100000;
                }
                written = 0;
            }
            break;
        case in_use => board_timer when timerafter(tick) :> void:
            relay_packet(packets, 0, incoming, result);
            if (!(result[1] & XVF_PLAYBACK_PLAYING)) {
                board <: CODEC_RESET_N | AMPLIFIER_OFF;
                in_use = 0;
            }
            tick += XS1_TIMER_MHZ * 100000;
            break;
        }
    }
}

static void accept_playback_packets(chanend packets)
{
    uint8_t buffer[XVF_PLAYBACK_PACKET_BYTES];
    uint8_t status[XVF_PLAYBACK_STATUS_BYTES];
    while (1) {
        unsigned length;
        packets :> length;
        for (unsigned i = 0; i < length; ++i) {
            unsigned byte;
            packets :> byte;
            buffer[i] = byte;
        }
        if (length)
            xvf_playback_command(buffer, length);
        xvf_playback_status(status);
        for (unsigned i = 0; i < XVF_PLAYBACK_STATUS_BYTES; ++i)
            packets <: (unsigned)status[i];
    }
}

static void provide_i2s_frames(server interface i2s_frame_callback_if i2s)
{
    int32_t current = 0;
    unsigned group_position = 0;
    while (1) {
        select {
        case i2s.init(i2s_config_t &?config, tdm_config_t &?unused):
            config.mclk_bclk_ratio = MCLK_TO_BCLK;
            config.mode = I2S_MODE_I2S;
            break;
        case i2s.restart_check() -> i2s_restart_t result:
            result = I2S_NO_RESTART;
            break;
        case i2s.receive(size_t count, int32_t samples[count]):
            break;
        case i2s.send(size_t count, int32_t samples[count]):
            if (group_position == 0)
                current = xvf_playback_next_sample();
            group_position = (group_position + 1) % DAC_FRAMES_PER_SAMPLE;
            for (unsigned i = 0; i < count; ++i)
                samples[i] = current;
            break;
        }
    }
}

void xvf_playback_dac(chanend packets)
{
    interface i2s_frame_callback_if i2s;
    if (!xvf_playback_init())
        return;
    par {
        accept_playback_packets(packets);
        provide_i2s_frames(i2s);
        // On xcore.ai the internal PLL is present on both X1D11 and tile-1 port 1D.
        i2s_frame_master(i2s, p_dac_data, 1, null, 0, 32,
                         p_dac_bclk, p_dac_lrclk, p_dac_mclk, dac_bclk);
    }
}

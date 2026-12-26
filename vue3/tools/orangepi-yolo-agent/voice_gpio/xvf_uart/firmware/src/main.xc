#include <platform.h>
#include <stdint.h>
#include <xs1.h>

#include "mic_array.h"
#include "xvf_pcm_frame.h"

#ifdef XVF_ENABLE_PLAYBACK
#include "i2c.h"
#undef port_t
#endif

extern "C" {
#include "sw_pll.h"
}

enum {
    MCLK_HZ = 24576000,
    PDM_CLOCK_HZ = 3072000,
    MIC_MUTE_MASK = 1u << 2,
    BOARD_PORT_MASK = 0xf,
    STARTUP_INDICATOR_TICKS = 250 * XS1_TIMER_MHZ * 1000,
};

on tile[0]: in port mclk = PORT_MIC_MCLK;
on tile[0]: port pdm_clock = PORT_MIC_PDM_CLOCK;
on tile[0]: port pdm_data = PORT_MIC_PDM_DATA;
on tile[0]: port p_board_mute = PORT_BOARD_MUTE;
on tile[0]: clock pdm_clock_block = XS1_CLKBLK_1;
on tile[1]: out port p_audio_uart_tx = PORT_AUDIO_UART_TX;

void xvf_uart_output(chanend pcm_frames, out port tx);

#ifdef XVF_ENABLE_PLAYBACK
void xvf_playback_bus(chanend mic_ready, chanend packets, port board,
                      server interface i2c_slave_callback_if control);
void xvf_playback_dac(chanend packets);
on tile[0]: port p_playback_scl = PORT_PLAYBACK_SCL;
on tile[0]: port p_playback_sda = PORT_PLAYBACK_SDA;
#endif

unsafe {
#ifndef XVF_ENABLE_PLAYBACK
static void initialize_microphone_status(void)
{
    timer startup_timer;
    unsigned start;

    // The red LED and microphone mute share X0D30. Pulse it before starting PDM.
    set_port_drive_high(p_board_mute);
    p_board_mute <: MIC_MUTE_MASK;
    startup_timer :> start;
    startup_timer when timerafter(start + STARTUP_INDICATOR_TICKS) :> void;

    // Switch the port to input before changing drive mode, then drive only X0D30 low.
    p_board_mute :> void;
    set_port_drive_low(p_board_mute);
    p_board_mute <: BOARD_PORT_MASK ^ MIC_MUTE_MASK;
}
#endif

static void forward_frames(chanend mic_frames, chanend pcm_frames)
{
    int32_t channels[XVF_MIC_CHANNELS * XVF_PCM_FRAME_SAMPLES];
    int16_t mono[XVF_PCM_FRAME_SAMPLES];
    uint32_t sequence = 0;
    while (1) {
        ma_frame_rx(channels, (chanend_t)mic_frames, XVF_MIC_CHANNELS, XVF_PCM_FRAME_SAMPLES);
        xvf_pcm_mix(channels, mono);
        pcm_frames <: sequence++;
        for (unsigned i = 0; i < XVF_PCM_FRAME_SAMPLES; ++i)
            pcm_frames <: (int32_t)mono[i];
    }
}

static void capture_mics(chanend clock_ready, chanend pcm_frames
#ifdef XVF_ENABLE_PLAYBACK
                         , chanend mic_ready
#endif
)
{
    unsigned ready;
    clock_ready :> ready;
    if (!ready)
        return;

    chan mic_frames;
    // X0D40 through X0D43 are bits 4 through 7 of the eight-bit PDM input.
    unsigned channel_map[XVF_MIC_CHANNELS] = {4, 5, 6, 7};
#ifdef XVF_ENABLE_PLAYBACK
    mic_ready :> ready;
#else
    initialize_microphone_status();
#endif
    pdm_rx_resources_t resources =
        PDM_RX_RESOURCES_SDR(mclk, pdm_clock, pdm_data, MCLK_HZ, PDM_CLOCK_HZ, pdm_clock_block);
    mic_array_init(&resources, channel_map, XVF_PCM_RATE);
    par {
        mic_array_start((chanend_t)mic_frames);
        forward_frames(mic_frames, pcm_frames);
    }
}

int main(void)
{
    chan clock_ready, pcm_frames;
#ifdef XVF_ENABLE_PLAYBACK
    chan mic_ready, playback_packets;
    interface i2c_slave_callback_if playback_control;
#endif
    par {
#ifdef XVF_ENABLE_PLAYBACK
        on tile[0]: capture_mics(clock_ready, pcm_frames, mic_ready);
        on tile[0]: i2c_slave(playback_control, p_playback_scl, p_playback_sda, 0x2d);
        on tile[0]: xvf_playback_bus(mic_ready, playback_packets, p_board_mute, playback_control);
#else
        on tile[0]: capture_mics(clock_ready, pcm_frames);
#endif
        on tile[1]: {
            // The board routes the application PLL output on X1D11 to X0D35.
            unsigned ready = sw_pll_fixed_clock(MCLK_HZ, SW_PLL_TILE_1) == SW_PLL_SUCCESS;
            clock_ready <: ready;
            if (ready) {
#ifdef XVF_ENABLE_PLAYBACK
                par {
                    xvf_uart_output(pcm_frames, p_audio_uart_tx);
                    xvf_playback_dac(playback_packets);
                }
#else
                xvf_uart_output(pcm_frames, p_audio_uart_tx);
#endif
            }
        }
    }
    return 0;
}
}

#include <stdint.h>
#include <uart.h>
#include "xvf_pcm_frame.h"

static void send_frames(chanend pcm_frames, streaming chanend uart_bytes)
{
    uint8_t frame[XVF_PCM_FRAME_BYTES];
    int16_t samples[XVF_PCM_FRAME_SAMPLES];
    while (1) {
        uint32_t sequence;
        pcm_frames :> sequence;
        for (unsigned i = 0; i < XVF_PCM_FRAME_SAMPLES; ++i) {
            int32_t sample;
            pcm_frames :> sample;
            samples[i] = (int16_t)sample;
        }
        xvf_pcm_pack(frame, sequence, samples);
        for (unsigned i = 0; i < XVF_PCM_FRAME_BYTES; ++i)
            uart_tx_streaming_write_byte(uart_bytes, frame[i]);
    }
}

/* The board application binds tx to X1D22. */
void xvf_uart_output(chanend pcm_frames, out port tx)
{
    enum { REF_CLOCK_HZ = 100000000 };
    streaming chan bytes;
    par {
        send_frames(pcm_frames, bytes);
        uart_tx_streaming(tx, bytes, (REF_CLOCK_HZ + XVF_UART_BAUD / 2) / XVF_UART_BAUD);
    }
}

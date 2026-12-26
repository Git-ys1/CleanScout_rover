#ifndef XVF_PCM_FRAME_H
#define XVF_PCM_FRAME_H

#include <stdint.h>

enum {
    XVF_MIC_CHANNELS = 4,
    XVF_PCM_RATE = 16000,
    XVF_UART_BAUD = 460800,
    XVF_PCM_FRAME_SAMPLES = 160,
    XVF_PCM_FRAME_BYTES = 4 + 4 + XVF_PCM_FRAME_SAMPLES * 2 + 4,
};

/* Input from the decimator is channel-major signed 32-bit PCM. */
void xvf_pcm_mix(const int32_t channels[XVF_MIC_CHANNELS * XVF_PCM_FRAME_SAMPLES],
                 int16_t mono[XVF_PCM_FRAME_SAMPLES]);

/* Pack one mono frame. Run this in the UART worker, outside the audio callback. */
void xvf_pcm_pack(uint8_t frame[XVF_PCM_FRAME_BYTES], uint32_t sequence,
                  const int16_t samples[XVF_PCM_FRAME_SAMPLES]);

#endif

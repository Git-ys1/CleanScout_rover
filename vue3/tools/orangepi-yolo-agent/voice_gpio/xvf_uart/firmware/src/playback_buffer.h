#ifndef XVF_PLAYBACK_BUFFER_H
#define XVF_PLAYBACK_BUFFER_H

#include <stdint.h>

enum {
    XVF_PLAYBACK_PACKET_BYTES = 70,
    XVF_PLAYBACK_STATUS_BYTES = 8,
    XVF_PLAYBACK_DATA = 1,
    XVF_PLAYBACK_START = 2,
    XVF_PLAYBACK_ABORT = 3,
    XVF_PLAYBACK_EOF = 4,
    XVF_PLAYBACK_MAGIC = 0xa7,
    XVF_PLAYBACK_PLAYING = 1,
    XVF_PLAYBACK_EOF_APPLIED = 2,
    XVF_PLAYBACK_FAULT = 4
};

#ifdef __XC__
extern "C" {
#endif
int xvf_playback_init(void);
void xvf_playback_command(const uint8_t packet[], unsigned size);
void xvf_playback_status(uint8_t reply[XVF_PLAYBACK_STATUS_BYTES]);
int32_t xvf_playback_next_sample(void);
#ifdef __XC__
}
#endif

#endif

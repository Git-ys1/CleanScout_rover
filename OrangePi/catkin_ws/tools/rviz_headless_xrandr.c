/* OGRE 1.9 needs a non-empty legacy XRandR mode list. The RK3588
 * desktop without HDMI has a valid framebuffer but reports zero modes.
 * Only loaded in RViz, never changes the server or display settings. */
#define _GNU_SOURCE
#include <X11/extensions/Xrandr.h>
#include <dlfcn.h>
#include <stdlib.h>

XRRScreenSize *XRRConfigSizes(XRRScreenConfiguration *conf, int *count)
{
    XRRScreenSize *(*get_sizes)(XRRScreenConfiguration *, int *) =
        dlsym(RTLD_NEXT, "XRRConfigSizes");
    XRRScreenSize *sizes = get_sizes(conf, count);
    if (sizes && *count > 0)
        return sizes;

    static XRRScreenSize screen;
    screen.width = atoi(getenv("CLB_SCREEN_W") ?: "1024");
    screen.height = atoi(getenv("CLB_SCREEN_H") ?: "768");
    screen.mwidth = screen.width * 254 / 960;
    screen.mheight = screen.height * 254 / 960;
    *count = 1;
    return &screen;
}

short *XRRConfigRates(XRRScreenConfiguration *conf, int id, int *count)
{
    short *(*get_rates)(XRRScreenConfiguration *, int, int *) =
        dlsym(RTLD_NEXT, "XRRConfigRates");
    short *rates = get_rates(conf, id, count);
    if (rates && *count > 0)
        return rates;
    static short rate = 60;
    *count = 1;
    return &rate;
}

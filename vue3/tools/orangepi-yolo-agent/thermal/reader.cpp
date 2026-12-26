// Linux I2C adapter for the vendor Melexis API. No Raspberry Pi dependencies.
#include <cstdint>
#include <cstdlib>
#include <cstdio>
#include <cmath>
#include <fcntl.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <linux/i2c.h>
#include <linux/i2c-dev.h>
#include "MLX90640_API.h"
static int fd = -1;
void MLX90640_I2CInit() {}
void MLX90640_I2CFreqSet(int) {}
int MLX90640_I2CRead(uint8_t addr, uint16_t reg, uint16_t count, uint16_t *out) {
    uint8_t cmd[2] = {uint8_t(reg >> 8), uint8_t(reg)};
    uint8_t data[1664];
    if (count > 832) return -1;
    i2c_msg msgs[2] = {{addr, 0, 2, cmd}, {addr, I2C_M_RD, uint16_t(count * 2), data}};
    i2c_rdwr_ioctl_data io = {msgs, 2};
    if (ioctl(fd, I2C_RDWR, &io) != 2) return -1;
    for (unsigned i = 0; i < count; ++i) out[i] = (uint16_t(data[2*i]) << 8) | data[2*i+1];
    if (reg == 0x8000 && count == 1 && !(out[0] & 0x0008)) usleep(2000);
    return 0;
}
int MLX90640_I2CWrite(uint8_t addr, uint16_t reg, uint16_t value) {
    uint8_t data[4] = {uint8_t(reg >> 8), uint8_t(reg), uint8_t(value >> 8), uint8_t(value)};
    i2c_msg msg = {addr, 0, 4, data};
    i2c_rdwr_ioctl_data io = {&msg, 1};
    return ioctl(fd, I2C_RDWR, &io) == 1 ? 0 : -1;
}
int MLX90640_I2CGeneralReset() { return -1; } // Do not reset unrelated devices.
int main(int argc, char **argv) {
    const char *bus = argc > 1 ? argv[1] : "/dev/i2c-2";
    fd = open(bus, O_RDWR);
    if (fd < 0) { perror(bus); return 1; }
    uint16_t ee[832], frame[834];
    paramsMLX90640 params;
    float temp[768] = {};
    if (MLX90640_DumpEE(0x33, ee) < 0 || MLX90640_ExtractParameters(ee, &params) < 0) return 2;
    if (MLX90640_SetRefreshRate(0x33, 3) < 0 || MLX90640_SetChessMode(0x33) < 0) return 3; // 4 Hz
    // Discard the buffered pre-start subpage. Both halves must be newly sampled.
    if (MLX90640_SynchFrame(0x33) < 0) return 4;
    int seen = 0;
    for (int i = 0; i < 8 && seen != 3; ++i) {
        int sub = MLX90640_GetFrameData(0x33, frame);
        if (sub < 0) return 4;
        float ta = MLX90640_GetTa(frame, &params);
        MLX90640_CalculateTo(frame, &params, 0.95f, ta - 8.0f, temp);
        seen |= 1 << sub;
    }
    if (seen != 3) return 5;
    MLX90640_BadPixelsCorrection(params.brokenPixels, temp, 1, &params);
    MLX90640_BadPixelsCorrection(params.outlierPixels, temp, 1, &params);
    for (float t : temp) if (!std::isfinite(t) || t < -40 || t > 300) return 6;
    printf("[");
    for (int i = 0; i < 768; ++i) printf("%s%.2f", i ? "," : "", temp[i]);
    printf("]\n");
    close(fd);
}

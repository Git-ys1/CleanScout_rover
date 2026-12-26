#define _GNU_SOURCE
#include <fcntl.h>
#include <inttypes.h>
#include <linux/gpio.h>
#include <linux/spi/spidev.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

/* Some Orange Pi images ship userspace GPIO headers older than the kernel. */
#ifndef GPIOHANDLE_SET_CONFIG_IOCTL
struct gpiohandle_config {
    uint32_t flags;
    uint8_t default_values[GPIOHANDLES_MAX];
    uint32_t padding[4];
};
#define GPIOHANDLE_SET_CONFIG_IOCTL _IOWR(0xB4, 0x0A, struct gpiohandle_config)
#define GPIOHANDLE_REQUEST_BIAS_PULL_UP (1UL << 5)
#define GPIOHANDLE_REQUEST_BIAS_PULL_DOWN (1UL << 6)
#endif

enum {
    SAMPLE_RATE = 16000,
    SLOT_BITS = 32,
    SLOTS = 2,
    EDGES_PER_SECOND = SAMPLE_RATE * SLOT_BITS * SLOTS * 2,
    GPIO_EXT_PORT = 0x70,
    REGISTER_PAGE_SIZE = 4096,
};

/* With 16-bit PCM in a 32-bit Philips I2S slot, the top bit belongs
 * to the preceding slot and its least-significant bit is zero. */
static uint32_t pack_slot(uint16_t sample)
{
    return (uint32_t)sample << (SLOT_BITS - 16 - 1);
}

static uint16_t unpack_slot(uint32_t received)
{
    return (uint16_t)(received >> (SLOT_BITS - 16 - 1));
}

static int self_test(void)
{
    if (pack_slot(0x8000) != 0x40000000 || unpack_slot(0xc0007fff) != 0x8000)
        return EXIT_FAILURE;
    for (uint32_t sample = 0; sample <= UINT16_MAX; ++sample) {
        if (unpack_slot(pack_slot((uint16_t)sample)) != (uint16_t)sample)
            return EXIT_FAILURE;
    }
    puts("Philips I2S bit positions and all PCM16 values verified");
    return EXIT_SUCCESS;
}

/* SPI reads or writes each 32-bit selected slot as a pair of 16-bit words,
 * first word on the wire first, with each word little-endian in memory. */
static uint16_t read_le16(const unsigned char *data)
{
    return (uint16_t)(data[0] | (uint16_t)data[1] << 8);
}

static void write_le16(unsigned char *data, uint16_t value)
{
    data[0] = (unsigned char)value;
    data[1] = (unsigned char)(value >> 8);
}

static int spi_format_stream(int pack)
{
    enum { RATE_RATIO = 48000 / SAMPLE_RATE, SPI_SLOT_BYTES = 4 };
    unsigned char pcm[2];
    unsigned char spi[RATE_RATIO * SPI_SLOT_BYTES];
    size_t input_size = pack ? sizeof(pcm) : sizeof(spi);
    size_t output_size = pack ? sizeof(spi) : sizeof(pcm);
    unsigned char *input = pack ? pcm : spi;
    const unsigned char *output = pack ? spi : pcm;
    size_t length;

    while ((length = fread(input, 1, input_size, stdin)) != 0) {
        if (length != input_size) {
            fprintf(stderr, "Incomplete PCM sample or SPI frame group\n");
            return EXIT_FAILURE;
        }
        if (pack) {
            uint32_t slot = pack_slot(read_le16(pcm));
            for (unsigned i = 0; i < RATE_RATIO; ++i) {
                write_le16(spi + i * SPI_SLOT_BYTES, (uint16_t)(slot >> 16));
                write_le16(spi + i * SPI_SLOT_BYTES + 2, (uint16_t)slot);
            }
        } else {
            int32_t accumulated = 0;
            for (unsigned i = 0; i < RATE_RATIO; ++i) {
                const unsigned char *slot = spi + i * SPI_SLOT_BYTES;
                uint32_t word = (uint32_t)read_le16(slot) << 16 | read_le16(slot + 2);
                accumulated += (int16_t)unpack_slot(word);
            }
            write_le16(pcm, (uint16_t)(accumulated / RATE_RATIO));
        }
        if (fwrite(output, 1, output_size, stdout) != output_size) {
            perror("Writing audio stream");
            return EXIT_FAILURE;
        }
    }
    return ferror(stdin) || fflush(stdout) == EOF ? EXIT_FAILURE : EXIT_SUCCESS;
}

#ifdef __aarch64__
static const off_t gpio3_base = 0xfec40000;

static inline uint64_t ticks(void)
{
    uint64_t count;
    __asm__ volatile("isb; mrs %0, cntvct_el0" : "=r"(count) :: "memory");
    return count;
}

static uint64_t timer_frequency(void)
{
    uint64_t frequency;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(frequency));
    return frequency;
}

static inline void wait_until(uint64_t deadline)
{
    while (ticks() < deadline)
        __asm__ volatile("yield");
}

static int read_property(const char *path, void *buffer, size_t size)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd == -1)
        return -1;
    ssize_t length = read(fd, buffer, size);
    close(fd);
    return length >= 0 ? (int)length : -1;
}

static int verify_board(void)
{
    char model[100] = {0};
    const unsigned char expected_reg[] = {0, 0, 0, 0, 0xfe, 0xc4, 0, 0, 0, 0, 0, 0, 0, 0, 1, 0};
    unsigned char actual_reg[sizeof(expected_reg)];
    if (read_property("/proc/device-tree/model", model, sizeof(model) - 1) < 0 ||
        strcmp(model, "RK3588 OPi 5 Max") ||
        read_property("/proc/device-tree/pinctrl/gpio@fec40000/reg", actual_reg, sizeof(actual_reg)) != (int)sizeof(actual_reg) ||
        memcmp(expected_reg, actual_reg, sizeof(expected_reg))) {
        fprintf(stderr, "This probe requires the Orange Pi 5 Max RK3588 GPIO3 register map\n");
        return -1;
    }
    return 0;
}

static void prefer_fast_core(void)
{
    cpu_set_t mask;
    if (sched_getaffinity(0, sizeof(mask), &mask) != 0)
        return;
    for (int cpu = CPU_SETSIZE - 1; cpu >= 0; --cpu) {
        if (CPU_ISSET(cpu, &mask)) {
            CPU_ZERO(&mask);
            CPU_SET(cpu, &mask);
            if (sched_setaffinity(0, sizeof(mask), &mask) != 0)
                perror("sched_setaffinity");
            return;
        }
    }
}

static int probe(int fast)
{
    if (verify_board())
        return EXIT_FAILURE;
    int mem = open("/dev/mem", O_RDONLY | O_SYNC | O_CLOEXEC);
    if (mem == -1) {
        perror("open /dev/mem read-only");
        return EXIT_FAILURE;
    }
    void *mapped = mmap(NULL, REGISTER_PAGE_SIZE, PROT_READ, MAP_SHARED, mem, gpio3_base);
    close(mem);
    if (mapped == MAP_FAILED) {
        perror("map GPIO3 read-only");
        return EXIT_FAILURE;
    }
    const volatile uint32_t *pins = (const volatile uint32_t *)((const char *)mapped + GPIO_EXT_PORT);
    prefer_fast_core();
    int realtime = 0;
    if (fast) {
        struct sched_param policy = {.sched_priority = 1};
        if (sched_setscheduler(0, SCHED_FIFO, &policy) == 0)
            realtime = 1;
        else
            perror("sched_setscheduler");
    }
    uint64_t rate = timer_frequency();
    const unsigned edges = EDGES_PER_SECOND / 4;
    unsigned delayed_edges = 0;
    uint64_t max_late_ticks = 0;
    uint32_t sampled = 0;
    uint64_t start = ticks() + rate / 1000;
    for (unsigned edge = 0; edge < edges; ++edge) {
        uint64_t next = start + (edge + 1) * rate / EDGES_PER_SECOND;
        wait_until(start + edge * rate / EDGES_PER_SECOND);
        sampled |= *pins;
        if (!fast)
            sampled |= *pins;
        uint64_t finished = ticks();
        if (finished > next) {
            uint64_t delay = finished - next;
            ++delayed_edges;
            if (delay > max_late_ticks)
                max_late_ticks = delay;
        }
    }
    printf("GPIO3 read-only I2S timing probe: rate=%u Hz realtime=%d reads_per_edge=%d edges=%u delayed=%u longest_delay_ns=%" PRIu64 " pins_seen=0x%08" PRIx32 "\n",
           SAMPLE_RATE, realtime, fast ? 1 : 2, edges, delayed_edges, max_late_ticks * 1000000000 / rate, sampled);
    munmap(mapped, REGISTER_PAGE_SIZE);
    return EXIT_SUCCESS;
}

struct header_gpio_bank {
    uint32_t base;
    unsigned pins[32];
};

static const struct header_gpio_bank header_banks[] = {
    {0xfd8a0000, {[13] = 8, [14] = 10, [15] = 5, [16] = 3}},
    {0xfec20000, {
        [0] = 11, [1] = 13, [2] = 15, [3] = 16, [4] = 18, [7] = 7,
        [8] = 22, [9] = 21, [10] = 19, [11] = 23, [12] = 24, [13] = 26,
        [14] = 28, [15] = 27, [30] = 32, [31] = 36,
    }},
    {0xfec40000, {[13] = 31, [14] = 33, [15] = 40, [16] = 38, [17] = 29, [18] = 35}},
    {0xfec50000, {[6] = 12, [7] = 37}},
};

static int measure_header_gpio(uint32_t base, unsigned frequency[32], uint32_t *transitions)
{
    const unsigned char expected_reg[] = {
        0, 0, 0, 0, (unsigned char)(base >> 24), (unsigned char)(base >> 16),
        (unsigned char)(base >> 8), (unsigned char)base, 0, 0, 0, 0, 0, 0, 1, 0,
    };
    unsigned char actual_reg[sizeof(expected_reg)];
    char path[96];
    snprintf(path, sizeof(path), "/proc/device-tree/pinctrl/gpio@%" PRIx32 "/reg", base);
    if (read_property(path, actual_reg, sizeof(actual_reg)) != (int)sizeof(actual_reg) ||
        memcmp(expected_reg, actual_reg, sizeof(actual_reg))) {
        fprintf(stderr, "GPIO register range does not match %s\n", path);
        return EXIT_FAILURE;
    }
    int mem = open("/dev/mem", O_RDONLY | O_SYNC | O_CLOEXEC);
    if (mem == -1) {
        perror("open /dev/mem read-only");
        return EXIT_FAILURE;
    }
    void *mapped = mmap(NULL, REGISTER_PAGE_SIZE, PROT_READ, MAP_SHARED, mem, (off_t)base);
    close(mem);
    if (mapped == MAP_FAILED) {
        perror("map GPIO pin levels read-only");
        return EXIT_FAILURE;
    }
    const volatile uint32_t *pins = (const volatile uint32_t *)((const char *)mapped + GPIO_EXT_PORT);
    uint64_t rate = timer_frequency();
    uint64_t start = ticks();
    uint64_t now;
    unsigned rising_edges[32] = {0};
    uint32_t prev = *pins;
    uint32_t changed = 0;
    do {
        uint32_t value = *pins;
        changed |= prev ^ value;
        uint32_t rising = ~prev & value;
        while (rising) {
            ++rising_edges[__builtin_ctz(rising)];
            rising &= rising - 1;
        }
        prev = value;
        now = ticks();
    } while (now - start < rate / 5);
    munmap(mapped, REGISTER_PAGE_SIZE);
    for (unsigned bit = 0; bit < 32; ++bit)
        frequency[bit] = (unsigned)((uint64_t)rising_edges[bit] * rate / (now - start));
    *transitions = changed;
    return EXIT_SUCCESS;
}

static int verify_spi_clocks(void)
{
    enum { DIN = 1 << 10, BCLK = 1 << 11, LRCK_BIT = 12 };
    unsigned frequency[32];
    uint32_t transitions;
    if (verify_board() || measure_header_gpio(header_banks[1].base, frequency, &transitions))
        return EXIT_FAILURE;
    unsigned word_hz = frequency[LRCK_BIT];
    fprintf(stderr, "SPI header LRCK approximately %u Hz, BCLK toggled=%u, microphone data toggled=%u\n",
            word_hz, !!(transitions & BCLK), !!(transitions & DIN));
    return word_hz >= 42000 && word_hz <= 50000 && (transitions & BCLK) ? EXIT_SUCCESS : EXIT_FAILURE;
}

static int scan_header_clocks(void)
{
    if (verify_board())
        return EXIT_FAILURE;
    unsigned total = 0;
    unsigned candidates = 0;
    for (unsigned i = 0; i < sizeof(header_banks) / sizeof(*header_banks); ++i) {
        unsigned frequency[32];
        uint32_t transitions;
        if (measure_header_gpio(header_banks[i].base, frequency, &transitions))
            return EXIT_FAILURE;
        for (unsigned bit = 0; bit < 32; ++bit) {
            unsigned pin = header_banks[i].pins[bit];
            if (pin == 0)
                continue;
            ++total;
            int candidate = frequency[bit] >= 42000 && frequency[bit] <= 50000;
            if (candidate || pin == 19 || pin == 23 || pin == 24)
                printf("Physical Pin %u: %u rising edges/sec\n", pin, frequency[bit]);
            candidates += candidate;
        }
    }
    printf("Scanned %u physical GPIO pins; %u frame-clock candidates\n", total, candidates);
    return candidates ? EXIT_SUCCESS : EXIT_FAILURE;
}

static int verify_gpio_clocks(const char *device_path)
{
    if (verify_board())
        return EXIT_FAILURE;
    int device = open(device_path, O_RDONLY | O_CLOEXEC);
    if (device == -1) {
        perror("open GPIO controller");
        return EXIT_FAILURE;
    }
    struct gpiochip_info info;
    if (ioctl(device, GPIO_GET_CHIPINFO_IOCTL, &info) == -1 || strcmp(info.label, "gpio1")) {
        fprintf(stderr, "Expected RK3588 GPIO1 controller\n");
        close(device);
        return EXIT_FAILURE;
    }
    struct gpiohandle_request request = {
        .lineoffsets = {10, 11, 12},
        .flags = GPIOHANDLE_REQUEST_INPUT,
        .consumer_label = "xvf3800-clock-test",
        .lines = 3,
    };
    if (ioctl(device, GPIO_GET_LINEHANDLE_IOCTL, &request) == -1) {
        perror("reserve audio pins as GPIO inputs");
        close(device);
        return EXIT_FAILURE;
    }
    close(device);
    int result = verify_spi_clocks();
    if (result != EXIT_SUCCESS) {
        struct gpiohandle_config pull_up = {
            .flags = GPIOHANDLE_REQUEST_INPUT | GPIOHANDLE_REQUEST_BIAS_PULL_UP,
        };
        struct gpiohandle_config pull_down = {
            .flags = GPIOHANDLE_REQUEST_INPUT | GPIOHANDLE_REQUEST_BIAS_PULL_DOWN,
        };
        struct gpiohandle_data up = {0};
        struct gpiohandle_data down = {0};
        if (ioctl(request.fd, GPIOHANDLE_SET_CONFIG_IOCTL, &pull_up) == 0 &&
            ioctl(request.fd, GPIOHANDLE_GET_LINE_VALUES_IOCTL, &up) == 0 &&
            ioctl(request.fd, GPIOHANDLE_SET_CONFIG_IOCTL, &pull_down) == 0 &&
            ioctl(request.fd, GPIOHANDLE_GET_LINE_VALUES_IOCTL, &down) == 0) {
            fprintf(stderr, "Input levels with weak pull-up/pull-down: Pin 19 %u/%u, Pin 23 %u/%u, Pin 24 %u/%u\n",
                    up.values[0], down.values[0], up.values[1], down.values[1], up.values[2], down.values[2]);
        } else {
            perror("check input levels with weak pull resistors");
        }
    }
    close(request.fd);
    return result;
}

static void spi_timeout(int signal_number)
{
    (void)signal_number;
}

static int spi_capture(unsigned seconds)
{
    enum { CLOCK_HZ = 48000, BIT_CLOCK_HZ = CLOCK_HZ * SLOT_BITS * SLOTS, FRAMES_PER_READ = 1024 };
    if (access("/proc/device-tree/spi@feb00000/spi-slave", F_OK) != 0) {
        fprintf(stderr, "SPI0 target mode is required\n");
        return EXIT_FAILURE;
    }
    if (verify_spi_clocks() != EXIT_SUCCESS)
        return EXIT_FAILURE;

    int device = open("/dev/spidev0.0", O_RDWR | O_CLOEXEC);
    if (device == -1) {
        perror("open SPI0");
        return EXIT_FAILURE;
    }
    uint8_t mode = SPI_MODE_0;
    uint8_t bits = 16;
    if (ioctl(device, SPI_IOC_WR_MODE, &mode) == -1 || ioctl(device, SPI_IOC_WR_BITS_PER_WORD, &bits) == -1) {
        perror("configure SPI0");
        close(device);
        return EXIT_FAILURE;
    }
    struct sigaction action = {.sa_handler = spi_timeout};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGALRM, &action, NULL) == -1) {
        perror("configure SPI read deadline");
        close(device);
        return EXIT_FAILURE;
    }

    unsigned remaining = seconds * CLOCK_HZ;
    unsigned char buffer[FRAMES_PER_READ * 4];
    while (remaining != 0) {
        unsigned frames = remaining < FRAMES_PER_READ ? remaining : FRAMES_PER_READ;
        struct spi_ioc_transfer request = {
            .rx_buf = (uintptr_t)buffer,
            .len = frames * 4,
            .speed_hz = BIT_CLOCK_HZ,
            .bits_per_word = bits,
        };
        alarm(2);
        int received = ioctl(device, SPI_IOC_MESSAGE(1), &request);
        alarm(0);
        if (received != (int)request.len) {
            if (received < 0)
                perror("SPI0 capture");
            else
                fprintf(stderr, "Short SPI0 capture of %d bytes\n", received);
            close(device);
            return EXIT_FAILURE;
        }
        if (fwrite(buffer, 1, request.len, stdout) != request.len) {
            perror("write captured SPI0 audio");
            close(device);
            return EXIT_FAILURE;
        }
        remaining -= frames;
    }
    close(device);
    return fflush(stdout) == EOF ? EXIT_FAILURE : EXIT_SUCCESS;
}
#endif

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "self-test"))
        return self_test();
    if (argc == 2 && !strcmp(argv[1], "spi-pack"))
        return spi_format_stream(1);
    if (argc == 2 && !strcmp(argv[1], "spi-unpack"))
        return spi_format_stream(0);
#ifdef __aarch64__
    if (argc == 2 && !strcmp(argv[1], "probe"))
        return probe(0);
    if (argc == 2 && !strcmp(argv[1], "probe-fast"))
        return probe(1);
    if (argc == 2 && !strcmp(argv[1], "spi-clocks"))
        return verify_spi_clocks();
    if (argc == 2 && !strcmp(argv[1], "header-clocks"))
        return scan_header_clocks();
    if (argc == 3 && !strcmp(argv[1], "gpio-clocks"))
        return verify_gpio_clocks(argv[2]);
    if (argc == 3 && !strcmp(argv[1], "spi-capture")) {
        char *rest;
        long seconds = strtol(argv[2], &rest, 10);
        if (*rest == '\0' && seconds >= 1 && seconds <= 8)
            return spi_capture((unsigned)seconds);
    }
#endif
    fprintf(stderr, "Usage: %s self-test|probe|probe-fast|spi-pack|spi-unpack|spi-clocks|header-clocks|gpio-clocks DEVICE|spi-capture SECONDS\n", argv[0]);
    return EXIT_FAILURE;
}

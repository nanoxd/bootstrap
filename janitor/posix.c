// Local calendar conversion and a last-resort deadline for a blocked system call.
// All ownership decisions, commands, child timeouts and locks live in Blood.
#define _XOPEN_SOURCE 700
#define _DARWIN_C_SOURCE
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

int64_t janitor_start(const char *text, size_t length) {
    char buf[64];
    if (!length || length >= sizeof buf) return -1;
    memcpy(buf, text, length);
    buf[length] = '\0';
    struct tm local = {0};
    char *end = strptime(buf, "%a %b %d %H:%M:%S %Y", &local);
    if (end != buf + length) return -1;
    local.tm_isdst = -1;
    return mktime(&local);
}

uint64_t janitor_stamp(int64_t seconds, char *buf, size_t size) {
    time_t now = seconds;
    struct tm local;
    if (!localtime_r(&now, &local)) return 0;
    return strftime(buf, size, "%Y-%m-%dT%H:%M:%S%z", &local);
}

// The handler must work even if a filesystem operation or the runtime is stuck.
// Never enter the allocator, a stdio stream or the Blood runtime here.
static char log_path[PATH_MAX];
static char deadline_line[256];
static size_t line_size;

static void expired(int signo) {
    (void)signo;
    int fd = open(log_path, O_CREAT | O_APPEND | O_WRONLY | O_NONBLOCK, 0644);
    if (fd < 0 || write(fd, deadline_line, line_size) < 0)
        (void)write(STDERR_FILENO, deadline_line, line_size);
    _exit(1);
}

int32_t janitor_alarm(uint32_t seconds, const char *path, size_t n,
                      const char *line, size_t len) {
    alarm(0);
    if (!seconds) return 0;
    if (n >= sizeof log_path || len >= sizeof deadline_line) return -1;
    memcpy(log_path, path, n);
    log_path[n] = '\0';
    memcpy(deadline_line, line, len);
    line_size = len;
    struct sigaction action = {0};
    action.sa_handler = expired;
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGALRM, &action, NULL) < 0) return -1;
    alarm(seconds);
    return 0;
}

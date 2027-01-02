/* Offline protocol fixture. No arguments, external input, network or subprocesses. */
#include <stdio.h>
#include <sys/resource.h>

int main(void) {
    const int data[] = {3, 5, 8, 13};
    int total = 0;
    struct rusage stats;
    puts("{\"type\":\"ready\",\"protocol\":\"agents.events.v1\"}");
    for (unsigned i = 0; i < sizeof(data) / sizeof(data[0]); ++i)
        total += data[i];
    puts("{\"type\":\"progress\",\"percent\":100}");
    if (getrusage(RUSAGE_SELF, &stats) != 0) return 1;
    long ms = (stats.ru_utime.tv_sec + stats.ru_stime.tv_sec) * 1000L
        + (stats.ru_utime.tv_usec + stats.ru_stime.tv_usec) / 1000L;
    printf("{\"type\":\"usage\",\"cpu_ms\":%ld,\"peak_memory_mib\":%ld}\n",
           ms, (stats.ru_maxrss + 1023L) / 1024L);
    printf("{\"type\":\"result\",\"status\":\"completed\",\"text\":\"sum=%d\"}\n", total);
    return fflush(stdout) == 0 ? 0 : 1;
}

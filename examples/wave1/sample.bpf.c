#include "vmlinux.h"
#include <bpf/bpf_helpers.h>

char LICENSE[] SEC("license") = "GPL";

volatile __u64 counter = 0;

SEC("tracepoint/syscalls/sys_enter_getpid")
int handle_getpid(void *ctx) {
    __sync_fetch_and_add(&counter, 1);
    return 0;
}

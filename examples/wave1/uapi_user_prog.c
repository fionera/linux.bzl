#include <linux/types.h>
#include <linux/version.h>
#include <stdio.h>

int main(void) {
    __u64 magic = 0x52554c45534c494eULL;
    printf("UAPI LINUX_VERSION_CODE=%d magic=0x%llx\n", LINUX_VERSION_CODE, (unsigned long long)magic);
    return (LINUX_VERSION_CODE >= KERNEL_VERSION(6, 12, 0)) ? 0 : 1;
}

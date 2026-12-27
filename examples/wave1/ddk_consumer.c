#include <linux/init.h>
#include <linux/module.h>
#include "ddk_api.h"
#include "ext_mod_a.h"

static int __init ddk_consumer_init(void) {
    int v = ddk_math_mul2(rules_linux_ext_add(10, 11));
    pr_info("ddk_consumer loaded: v=%d\n", v);
    return 0;
}
static void __exit ddk_consumer_exit(void) {}
module_init(ddk_consumer_init);
module_exit(ddk_consumer_exit);
MODULE_LICENSE("GPL");
MODULE_VERSION("1.0");
MODULE_DESCRIPTION("DDK headers + library + module consumer test");

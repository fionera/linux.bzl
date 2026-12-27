#include <linux/init.h>
#include <linux/module.h>
#include "e2e_mod_a.h"

int e2e_mod_a_mul(int a, int b) { return a * b; }
EXPORT_SYMBOL_GPL(e2e_mod_a_mul);

static int __init e2e_mod_a_init(void) {
    pr_info("e2e_mod_a: init ok\n");
    return 0;
}
static void __exit e2e_mod_a_exit(void) {}
module_init(e2e_mod_a_init);
module_exit(e2e_mod_a_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Consumer E2E module A");

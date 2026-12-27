#include <linux/init.h>
#include <linux/module.h>
#include "e2e_mod_a.h"

static int __init e2e_mod_b_init(void) {
    pr_info("e2e_mod_b: 6 * 7 = %d\n", e2e_mod_a_mul(6, 7));
    return 0;
}
static void __exit e2e_mod_b_exit(void) {}
module_init(e2e_mod_b_init);
module_exit(e2e_mod_b_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Consumer E2E module B chained on A");

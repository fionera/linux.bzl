#include <linux/init.h>
#include <linux/module.h>
#include "ext_mod_a.h"

static int __init ext_mod_b_init(void)
{
    pr_info("ext_mod_b loaded: sum=%d\n", rules_linux_ext_add(20, 2));
    return 0;
}

static void __exit ext_mod_b_exit(void)
{
    pr_info("ext_mod_b unloaded\n");
}

module_init(ext_mod_b_init);
module_exit(ext_mod_b_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("rules_linux example out-of-tree module B depending on A");

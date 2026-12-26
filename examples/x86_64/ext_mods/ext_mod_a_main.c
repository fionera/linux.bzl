#include <linux/init.h>
#include <linux/module.h>
#include <linux/utsname.h>
#include "ext_mod_a.h"

extern int rules_linux_ext_helper(int x);

int rules_linux_ext_add(int a, int b)
{
    return rules_linux_ext_helper(a) + b;
}
EXPORT_SYMBOL_GPL(rules_linux_ext_add);

static int __init ext_mod_a_init(void)
{
    pr_info("ext_mod_a loaded on %s\n", init_utsname()->release);
    return 0;
}

static void __exit ext_mod_a_exit(void)
{
    pr_info("ext_mod_a unloaded\n");
}

module_init(ext_mod_a_init);
module_exit(ext_mod_a_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("rules_linux example out-of-tree module A");

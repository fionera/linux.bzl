#include <linux/init.h>
#include <linux/module.h>
#include "ext_mod_a.h"

static int __init legacy_drv_init(void)
{
    int sum = rules_linux_ext_add(20, 22);
    pr_info("%s: rules_linux_ext_add(20, 22) = %d\n", LEGACY_DRV_BANNER, sum);
    return 0;
}

static void __exit legacy_drv_exit(void)
{
    pr_info("%s: unloaded\n", LEGACY_DRV_BANNER);
}

module_init(legacy_drv_init);
module_exit(legacy_drv_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Legacy M=... Kbuild external module chained against ext_mod_a");

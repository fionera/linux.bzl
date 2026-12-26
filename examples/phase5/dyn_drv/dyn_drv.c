#include <linux/init.h>
#include <linux/module.h>

static int __init dyn_drv_init(void) { return 0; }
static void __exit dyn_drv_exit(void) {}
module_init(dyn_drv_init);
module_exit(dyn_drv_exit);
MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Driver built against linux_dynamic_kernel via identical KernelSdkInfo contract");

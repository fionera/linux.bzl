.section .text, "ax"
.globl _text
.globl _stext
.globl _etext
.globl startup_64
_text:
_stext:
startup_64:
    nop
_etext:

.section .init.text, "ax"
.globl _sinittext
.globl __inittext_end
_sinittext:
    nop
__inittext_end:

.section .rodata, "a"
.globl __start_rodata
.globl __end_rodata
__start_rodata:
    .quad 0
__end_rodata:

.section .modinfo, "a"
    .asciz "vermagic=stub"

.section .orc_unwind, "a"
    .space 12
.section .orc_unwind_ip, "a"
    .space 8

.section .data, "aw"
.globl _sdata
.globl _edata
_sdata:
    .quad 0
_edata:

.section .bss, "aw", @nobits
.globl __bss_start
.globl __bss_stop
.globl _end
__bss_start:
    .space 64
__bss_stop:
_end:

.section __ex_table, "a"
    .space 48

.section .init.data, "aw"
.globl main_extable_sort_needed
.type main_extable_sort_needed, %object
main_extable_sort_needed:
    .long 1
.size main_extable_sort_needed, 4
.globl __start_mcount_loc
.globl __stop_mcount_loc
__start_mcount_loc:
__stop_mcount_loc:

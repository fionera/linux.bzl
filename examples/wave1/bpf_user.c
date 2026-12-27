#include <stdio.h>
#include "sample_skel.skel.h"

int main(void) {
    /* Verify the generated CO-RE BPF skeleton symbol links cleanly against source-built libbpf! */
    printf("BPF skeleton open fn ptr: %p\n", (void *)sample_skel__open);
    return sample_skel__open != NULL ? 0 : 1;
}

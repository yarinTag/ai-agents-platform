/* Verify actual KVM guest execution on a disposable x86_64 Linux host. */
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/kvm.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

static void system_error(const char *operation)
{
    perror(operation);
    exit(EXIT_FAILURE);
}

int main(void)
{
    int kvm = open("/dev/kvm", O_RDWR | O_CLOEXEC);
    if (kvm < 0)
        system_error("open /dev/kvm");

    int version = ioctl(kvm, KVM_GET_API_VERSION, 0UL);
    if (version != KVM_API_VERSION) {
        fprintf(stderr, "Unexpected KVM API version: %d\n", version);
        return EXIT_FAILURE;
    }

    int vm = ioctl(kvm, KVM_CREATE_VM, 0UL);
    if (vm < 0)
        system_error("KVM_CREATE_VM");

    const size_t page_size = 4096;
    unsigned char *memory = mmap(NULL, page_size, PROT_READ | PROT_WRITE,
                                 MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    if (memory == MAP_FAILED)
        system_error("mmap guest memory");
    memory[0] = 0xf4;  /* x86 HLT instruction */

    struct kvm_userspace_memory_region region = {
        .slot = 0,
        .guest_phys_addr = 0,
        .memory_size = page_size,
        .userspace_addr = (uintptr_t)memory,
    };
    if (ioctl(vm, KVM_SET_USER_MEMORY_REGION, &region) < 0)
        system_error("KVM_SET_USER_MEMORY_REGION");

    int vcpu = ioctl(vm, KVM_CREATE_VCPU, 0UL);
    if (vcpu < 0)
        system_error("KVM_CREATE_VCPU");
    int run_size = ioctl(kvm, KVM_GET_VCPU_MMAP_SIZE, 0UL);
    if (run_size < 0)
        system_error("KVM_GET_VCPU_MMAP_SIZE");
    if ((size_t)run_size < sizeof(struct kvm_run)) {
        fprintf(stderr, "Invalid KVM run mapping size\n");
        return EXIT_FAILURE;
    }
    struct kvm_run *run = mmap(NULL, (size_t)run_size, PROT_READ | PROT_WRITE, MAP_SHARED, vcpu, 0);
    if (run == MAP_FAILED)
        system_error("mmap vCPU run state");

    struct kvm_sregs segments;
    if (ioctl(vcpu, KVM_GET_SREGS, &segments) < 0)
        system_error("KVM_GET_SREGS");
    segments.cs.base = 0;
    segments.cs.selector = 0;
    if (ioctl(vcpu, KVM_SET_SREGS, &segments) < 0)
        system_error("KVM_SET_SREGS");
    struct kvm_regs registers = {.rip = 0, .rflags = 2};
    if (ioctl(vcpu, KVM_SET_REGS, &registers) < 0)
        system_error("KVM_SET_REGS");

    if (ioctl(vcpu, KVM_RUN, 0UL) < 0)
        system_error("KVM_RUN");
    if (run->exit_reason != KVM_EXIT_HLT) {
        fprintf(stderr, "Unexpected KVM exit reason: %u\n", run->exit_reason);
        return EXIT_FAILURE;
    }
    puts("KVM guest executed HLT and exited successfully");
    return EXIT_SUCCESS;
}

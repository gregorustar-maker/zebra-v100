#!/usr/bin/python3 -I
"""Cold-only CUDA Driver API check. Runs inside the isolated GV100 view."""
import ctypes as c
import sys


def main(expected):
    cuda = c.CDLL('libcuda.so.1')
    def check(code, name):
        if code:
            raise RuntimeError(f'{name}: CUDA {code}')
    check(cuda.cuInit(0), 'init')
    count = c.c_int()
    check(cuda.cuDeviceGetCount(c.byref(count)), 'count')
    indices = {}
    for i in range(count.value):
        bus = c.create_string_buffer(32)
        check(cuda.cuDeviceGetPCIBusId(bus, len(bus), i), 'pci')
        indices[bus.value.decode().lower()] = i
    if sorted(indices) != sorted(expected):
        raise RuntimeError(f'wrong CUDA inventory {indices}')
    # Transfer all addressable chunks twice, in opposite polarities. Keep
    # allocations live until readback to catch aliases across chunk boundaries.
    for bdf in expected:
        ctx = c.c_void_p()
        check(cuda.cuCtxCreate_v2(c.byref(ctx), 0, indices[bdf]), 'context')
        free, total = c.c_size_t(), c.c_size_t()
        check(cuda.cuMemGetInfo_v2(c.byref(free), c.byref(total)), 'free')
        size = 64 << 20
        blocks = []
        for _ in range((free.value - (256 << 20)) // size):
            ptr = c.c_uint64()
            check(cuda.cuMemAlloc_v2(c.byref(ptr), c.c_size_t(size)), 'alloc')
            blocks.append(ptr)
        if not blocks:
            raise RuntimeError('insufficient HBM')
        buf = c.create_string_buffer(size)
        compare = c.CDLL(None).memcmp
        compare.argtypes = (c.c_void_p, c.c_void_p, c.c_size_t)
        expected_block = c.create_string_buffer(size)
        for seed in (0x55555555, 0xaaaaaaaa):
            for i, ptr in enumerate(blocks):
                check(cuda.cuMemsetD32_v2(ptr, c.c_uint(seed ^ i), c.c_size_t(size//4)), 'fill')
            for i, ptr in enumerate(blocks):
                check(cuda.cuMemcpyDtoH_v2(buf, ptr, c.c_size_t(size)), 'read')
                # Compare the full block without a second 64 MiB bytes copy.
                pattern = (seed ^ i).to_bytes(4, 'little') * (1<<16)
                for off in range(0,size,len(pattern)):
                    c.memmove(c.addressof(expected_block)+off,pattern,len(pattern))
                if compare(buf,expected_block,size):
                    print('MISMATCH', bdf, i, flush=True)
                    check(cuda.cuCtxDestroy_v2(ctx), 'destroy')
                    return 42
        check(cuda.cuCtxDestroy_v2(ctx), 'destroy')
        print('PASS', bdf, len(blocks)*64, 'MiB x2', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

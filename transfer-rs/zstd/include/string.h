// The freestanding wasm32 build uses clang intrinsics, not a hosted libc.
#pragma once
#include <stddef.h>
#define memcpy __builtin_memcpy
#define memmove __builtin_memmove
#define memset __builtin_memset
static inline int memcmp(const void *a, const void *b, size_t len) {
    const unsigned char *x = a, *y = b;
    for (size_t i = 0; i < len; ++i) if (x[i] != y[i]) return x[i] - y[i];
    return 0;
}

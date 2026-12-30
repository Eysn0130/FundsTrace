// No heap is exposed to libzstd. The one-shot encoder uses a Rust-owned static context.
#pragma once
#include <stddef.h>
static inline void *malloc(size_t n) { (void)n; return NULL; }
static inline void *calloc(size_t n, size_t m) { (void)n; (void)m; return NULL; }
static inline void free(void *p) { (void)p; }
static inline void abort(void) { __builtin_trap(); }

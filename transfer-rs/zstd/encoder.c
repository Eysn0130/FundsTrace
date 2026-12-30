// Thin ABI around the official Zstandard single-threaded encoder. Rust owns
// allocation, source limits, output budget and the transport benefit policy.
#define ZSTD_STRIP_ERROR_STRINGS
#include "zstd.c"

size_t zstd_workspace(int level, unsigned window_log) {
    ZSTD_compressionParameters params = ZSTD_getCParams(level, ZSTD_CONTENTSIZE_UNKNOWN, 0);
    params.windowLog = window_log;
    if (level == 18) {
        params.hashLog = 21;
        params.chainLog = 22;
    }
    size_t size = ZSTD_estimateCCtxSize_usingCParams(params);
    return ZSTD_isError(size) ? 0 : size;
}

int zstd_encode(void *workspace, size_t space, const void *src, size_t len,
                void *dst, size_t capacity, int level, unsigned window_log) {
    ZSTD_CCtx *ctx = ZSTD_initStaticCCtx(workspace, space);
    if (ctx == NULL || ZSTD_isError(ZSTD_CCtx_setParameter(ctx, ZSTD_c_compressionLevel, level))
        || ZSTD_isError(ZSTD_CCtx_setParameter(ctx, ZSTD_c_windowLog, window_log))
        || (level == 18 && (ZSTD_isError(ZSTD_CCtx_setParameter(ctx, ZSTD_c_hashLog, 21))
                         || ZSTD_isError(ZSTD_CCtx_setParameter(ctx, ZSTD_c_chainLog, 22))))
        || ZSTD_isError(ZSTD_CCtx_setParameter(ctx, ZSTD_c_contentSizeFlag, 0))) return -1;
    size_t result = ZSTD_compress2(ctx, dst, capacity, src, len);
    if (!ZSTD_isError(result)) return (int)result;
    return ZSTD_getErrorCode(result) == ZSTD_error_dstSize_tooSmall ? 0 : -1;
}

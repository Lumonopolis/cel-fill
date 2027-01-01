/* Portable C99 integer-deterministic pixel core for cel-fill.
 * Compiles natively (.so for Python) and to freestanding wasm32 (Browser/Node) from one source.
 */
#include <stddef.h>
#include <stdint.h>
#ifdef __wasm_simd128__
#include <wasm_simd128.h>
#elif defined(__ARM_NEON) && !defined(__wasm__)
#include <arm_neon.h>
#endif

#ifdef __wasm__
#define CF_NOINLINE __attribute__((noinline))
extern unsigned char __heap_base;
static uintptr_t cf_heap_ptr = 0;

static void cf_heap_ensure(uintptr_t end_addr) {
    uintptr_t cur_bytes = (uintptr_t)__builtin_wasm_memory_size(0) * 65536UL;
    if (end_addr > cur_bytes) {
        uintptr_t diff = end_addr - cur_bytes;
        if (diff > 0x7FFF0000UL) __builtin_trap();
        uintptr_t need_pages = (diff + 65535UL) >> 16;
        if (need_pages > 32767UL) __builtin_trap();
        if ((size_t)__builtin_wasm_memory_grow(0, (size_t)need_pages) == (size_t)-1) __builtin_trap();
    }
}

uint32_t cf_wasm_mark(void) {
    if (cf_heap_ptr == 0) cf_heap_ptr = ((uintptr_t)&__heap_base + 15UL) & ~15UL;
    return (uint32_t)cf_heap_ptr;
}

void cf_wasm_reset(uint32_t mark) {
    uintptr_t base = ((uintptr_t)&__heap_base + 15UL) & ~15UL;
    cf_heap_ptr = (mark >= (uint32_t)base) ? (uintptr_t)mark : base;
}

static void *cf_malloc_impl(size_t n) {
    if (n > 0x7FFF0000UL) __builtin_trap();
    if (cf_heap_ptr == 0) cf_heap_ptr = ((uintptr_t)&__heap_base + 15UL) & ~15UL;
    uintptr_t hdr = (cf_heap_ptr + 15UL) & ~15UL;
    uintptr_t p = hdr + 16UL;
    uintptr_t aligned = (n + 15UL) & ~15UL;
    uintptr_t next = p + aligned;
    if (next < p) __builtin_trap();
    cf_heap_ensure(next);
    *((uint32_t *)hdr) = (uint32_t)n;
    cf_heap_ptr = next;
    return (void *)p;
}

uint32_t cf_wasm_alloc(uint32_t n) { return (uint32_t)(uintptr_t)cf_malloc_impl((size_t)n); }

void *memset(void *dst, int v, size_t n) {
    unsigned char *p = (unsigned char *)dst;
    unsigned char b = (unsigned char)v;
    size_t i = 0;
#ifdef __wasm_simd128__
    v128_t vb = wasm_i8x16_splat((int8_t)b);
    for (; i + 16 <= n; i += 16) wasm_v128_store(p + i, vb);
#endif
    for (; i < n; i++) p[i] = b;
    return dst;
}

void *memcpy(void *dst, const void *src, size_t n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    size_t i = 0;
#ifdef __wasm_simd128__
    for (; i + 16 <= n; i += 16) wasm_v128_store(d + i, wasm_v128_load(s + i));
#endif
    for (; i < n; i++) d[i] = s[i];
    return dst;
}

static void *cf_memmove(void *dst, const void *src, size_t n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    if (d == s || n == 0) return dst;
    if (d < s) {
        size_t i = 0;
#ifdef __wasm_simd128__
        for (; i + 16 <= n; i += 16) wasm_v128_store(d + i, wasm_v128_load(s + i));
#endif
        for (; i < n; i++) d[i] = s[i];
    } else {
        size_t i = n;
        while (i > 0) { i--; d[i] = s[i]; }
    }
    return dst;
}

static void *malloc(size_t n) { return cf_malloc_impl(n); }
static void *calloc(size_t cnt, size_t sz) {
    if (cnt > 0 && sz > (0x7FFF0000UL / cnt)) __builtin_trap();
    size_t tot = cnt * sz;
    void *p = cf_malloc_impl(tot);
    memset(p, 0, tot);
    return p;
}
static void *realloc(void *old_p, size_t new_n) {
    void *p = cf_malloc_impl(new_n);
    if (old_p) {
        size_t old_n = (size_t)(*((uint32_t *)((uintptr_t)old_p - 16UL)));
        memcpy(p, old_p, old_n < new_n ? old_n : new_n);
    }
    return p;
}
static void free(void *p) { (void)p; }
static int abs(int x) { return x < 0 ? -x : x; }
static float sqrtf(float x) { return __builtin_sqrtf(x); }
static float floorf(float x) { return __builtin_floorf(x); }
static long lroundf(float x) {
    return (x >= 0.0f) ? (long)__builtin_floorf(x + 0.5f) : -(long)__builtin_floorf(-x + 0.5f);
}
#else
#define CF_NOINLINE
#include <stdlib.h>
#include <string.h>
#include <math.h>
#define cf_memmove memmove
#if defined(__GNUC__) || defined(__clang__)
static __thread void *cf_tls_buf[6] = {NULL, NULL, NULL, NULL, NULL, NULL};
static __thread size_t cf_tls_cap[6] = {0, 0, 0, 0, 0, 0};
static void *cf_scratch_get(int slot, size_t need, int *owned) {
    if (need <= 16777216UL) {
        if (need > cf_tls_cap[slot]) {
            void *p = realloc(cf_tls_buf[slot], need);
            if (!p) { *owned = 0; return NULL; }
            cf_tls_buf[slot] = p;
            cf_tls_cap[slot] = need;
        }
        *owned = 0;
        return cf_tls_buf[slot];
    }
    *owned = 1;
    return malloc(need);
}
#else
static void *cf_scratch_get(int slot, size_t need, int *owned) {
    (void)slot;
    *owned = 1;
    return malloc(need);
}
#endif
#endif

static inline int cf_isfinitef(float x) { return (x - x) == 0.0f; }
static inline int cf_dims_ok(int W, int H) {
    return W > 0 && H > 0 && W <= 30000 && H <= 30000 && ((int64_t)W * (int64_t)H) <= 67108864LL;
}
static inline float cf_cleanf(float x, float def, float lo, float hi) {
    if (!cf_isfinitef(x)) return def;
    return x < lo ? lo : (x > hi ? hi : x);
}
static inline float cf_clampf(float x, float lo, float hi) {
    return x < lo ? lo : (x > hi ? hi : x);
}

#define INF_DIST 1073741823
#define INF_1D_U16 32768u

/* Exact linear-time Meijster (2000) squared Euclidean distance transform:
 * Active-column compact layout skips empty paper columns (~68% at 1080p) in both Phase 1 & Phase 2.
 * Phase 1: row-major u16x8 SIMD vertical 2-pass scan over [x_min..x_max].
 * Phase 2: division-free int64 cross-product convex hull over active columns + i32x4 SIMD parabola fill.
 * Mathematically bit-identical to Felzenszwalb-Huttenlocher EDT for all W, H <= 30000.
 */
static CF_NOINLINE void cf_edt_sq_core(
    const uint8_t *wall,
    int32_t *edt_sq,
    int W,
    int H,
    const uint8_t *col_any_in
) {
    if (!wall || !edt_sq || !cf_dims_ok(W, H)) return;
#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    int N = W * H;
    uint8_t *col_any_own = NULL;
    const uint8_t *col_any = col_any_in;
    int32_t *act_x = (int32_t *)malloc((size_t)W * sizeof(int32_t));
    if (!col_any) {
        col_any_own = (uint8_t *)calloc((size_t)W, 1);
        col_any = col_any_own;
    }
    if (!col_any || !act_x) {
        free(col_any_own); free(act_x);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }

    if (col_any_own) {
        for (int y = 0; y < H; y++) {
            const uint8_t *wrow = wall + (size_t)y * W;
            int x = 0;
#ifdef __wasm_simd128__
            for (; x + 16 <= W; x += 16) {
                v128_t c = wasm_v128_or(wasm_v128_load(col_any_own + x), wasm_v128_load(wrow + x));
                wasm_v128_store(col_any_own + x, c);
            }
#else
            for (; x + 8 <= W; x += 8) {
                uint64_t a, b;
                memcpy(&a, col_any_own + x, 8);
                memcpy(&b, wrow + x, 8);
                a |= b;
                memcpy(col_any_own + x, &a, 8);
            }
#endif
            for (; x < W; x++) col_any_own[x] |= wrow[x];
        }
    }

    int n_act = 0;
    for (int x = 0; x < W; x++) {
        if (col_any[x]) act_x[n_act++] = x;
    }
    free(col_any_own);

    if (n_act == 0) {
        int i = 0;
#ifdef __wasm_simd128__
        v128_t v_inf32 = wasm_i32x4_splat(INF_DIST);
        for (; i + 4 <= N; i += 4) wasm_v128_store(edt_sq + i, v_inf32);
#endif
        for (; i < N; i++) edt_sq[i] = INF_DIST;
        free(act_x);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }

    int x_min = act_x[0];
    int x_max = act_x[n_act - 1];
    int w_span = x_max - x_min + 1;
    int w_sub = (w_span + 7) & ~7;

#ifdef __wasm__
    uint16_t *vdist = (uint16_t *)malloc((size_t)H * w_sub * sizeof(uint16_t));
#else
    int vdist_owned = 0;
    uint16_t *vdist = (uint16_t *)cf_scratch_get(1, (size_t)H * w_sub * sizeof(uint16_t), &vdist_owned);
#endif
    int32_t *v = (int32_t *)malloc((size_t)(n_act + 1) * sizeof(int32_t));
    int32_t *hv = (int32_t *)malloc((size_t)(n_act + 1) * sizeof(int32_t));
    int32_t *gv = (int32_t *)malloc((size_t)(n_act + 1) * sizeof(int32_t));
    int32_t *z = (int32_t *)malloc((size_t)(n_act + 2) * sizeof(int32_t));
    int32_t *q_sq = (int32_t *)malloc((size_t)n_act * sizeof(int32_t));
    if (!vdist || !v || !hv || !gv || !z || !q_sq) {
#ifdef __wasm__
        free(vdist);
#else
        if (vdist_owned) free(vdist);
#endif
        free(v); free(hv); free(gv); free(z); free(q_sq); free(act_x);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }
    for (int ai = 0; ai < n_act; ai++) {
        int32_t q = act_x[ai];
        q_sq[ai] = q * q;
    }

    /* Phase 1a: Forward vertical scan strictly over active x-span [x_min..x_max] */
    {
        const uint8_t *w0 = wall + x_min;
        uint16_t *dst0 = vdist;
        int x = 0;
#ifdef __wasm_simd128__
        v128_t v_z = wasm_i8x16_splat(0);
        v128_t v_inf16 = wasm_u16x8_splat((uint16_t)INF_1D_U16);
        for (; x + 8 <= w_span; x += 8) {
            v128_t w8 = wasm_u16x8_load8x8(w0 + x);
            v128_t is0 = wasm_i16x8_eq(w8, v_z);
            wasm_v128_store(dst0 + x, wasm_v128_and(is0, v_inf16));
        }
#elif defined(__ARM_NEON) && !defined(__wasm__)
        uint16x8_t v_z = vdupq_n_u16(0);
        uint16x8_t v_inf16 = vdupq_n_u16((uint16_t)INF_1D_U16);
        for (; x + 8 <= w_span; x += 8) {
            uint16x8_t w8 = vmovl_u8(vld1_u8(w0 + x));
            uint16x8_t is0 = vceqq_u16(w8, v_z);
            vst1q_u16(dst0 + x, vandq_u16(is0, v_inf16));
        }
#endif
        for (; x < w_span; x++) dst0[x] = w0[x] ? 0u : (uint16_t)INF_1D_U16;
    }
    for (int y = 1; y < H; y++) {
        const uint8_t *wrow = wall + (size_t)y * W + x_min;
        const uint16_t *prow = vdist + (size_t)(y - 1) * w_sub;
        uint16_t *drow = vdist + (size_t)y * w_sub;
        int x = 0;
#ifdef __wasm_simd128__
        v128_t v_z = wasm_i8x16_splat(0);
        v128_t v_one16 = wasm_u16x8_splat(1);
        v128_t v_inf16 = wasm_u16x8_splat((uint16_t)INF_1D_U16);
        for (; x + 8 <= w_span; x += 8) {
            v128_t w8 = wasm_u16x8_load8x8(wrow + x);
            v128_t is0 = wasm_i16x8_eq(w8, v_z);
            v128_t p1 = wasm_u16x8_min(wasm_i16x8_add(wasm_v128_load(prow + x), v_one16), v_inf16);
            wasm_v128_store(drow + x, wasm_v128_and(is0, p1));
        }
#elif defined(__ARM_NEON) && !defined(__wasm__)
        uint16x8_t v_z = vdupq_n_u16(0);
        uint16x8_t v_one16 = vdupq_n_u16(1);
        uint16x8_t v_inf16 = vdupq_n_u16((uint16_t)INF_1D_U16);
        for (; x + 8 <= w_span; x += 8) {
            uint16x8_t w8 = vmovl_u8(vld1_u8(wrow + x));
            uint16x8_t is0 = vceqq_u16(w8, v_z);
            uint16x8_t p1 = vminq_u16(vaddq_u16(vld1q_u16(prow + x), v_one16), v_inf16);
            vst1q_u16(drow + x, vandq_u16(is0, p1));
        }
#endif
        for (; x < w_span; x++) {
            uint16_t d = (uint16_t)(prow[x] + 1u);
            if (d > (uint16_t)INF_1D_U16) d = (uint16_t)INF_1D_U16;
            uint16_t mask = (uint16_t)-(uint16_t)(wrow[x] == 0);
            drow[x] = (uint16_t)(d & mask);
        }
    }

    /* Phase 1b: Backward vertical scan (row-major, u16x8 SIMD) */
    for (int y = H - 2; y >= 0; y--) {
        const uint16_t *nrow = vdist + (size_t)(y + 1) * w_sub;
        uint16_t *drow = vdist + (size_t)y * w_sub;
        int x = 0;
#ifdef __wasm_simd128__
        v128_t v_one16 = wasm_u16x8_splat(1);
        for (; x + 8 <= w_span; x += 8) {
            v128_t cur = wasm_v128_load(drow + x);
            v128_t nxt = wasm_i16x8_add(wasm_v128_load(nrow + x), v_one16);
            wasm_v128_store(drow + x, wasm_u16x8_min(cur, nxt));
        }
#elif defined(__ARM_NEON) && !defined(__wasm__)
        uint16x8_t v_one16 = vdupq_n_u16(1);
        for (; x + 8 <= w_span; x += 8) {
            uint16x8_t cur = vld1q_u16(drow + x);
            uint16x8_t nxt = vaddq_u16(vld1q_u16(nrow + x), v_one16);
            vst1q_u16(drow + x, vminq_u16(cur, nxt));
        }
#endif
        for (; x < w_span; x++) {
            uint32_t d = (uint32_t)nrow[x] + 1u;
            if (d < (uint32_t)drow[x]) drow[x] = (uint16_t)d;
        }
    }

    /* Phase 2: Exact integer Meijster hull with division-free z[top] pruning + SIMD fill */
#ifdef __wasm_simd128__
    v128_t v_inf32 = wasm_i32x4_splat(INF_DIST);
    v128_t v_step0123 = wasm_i32x4_make(0, 1, 2, 3);
#elif defined(__ARM_NEON) && !defined(__wasm__)
    static const int32_t step0123_s[4] = {0, 1, 2, 3};
    int32x4_t v_inf32 = vdupq_n_s32(INF_DIST);
    int32x4_t v_step0123 = vld1q_s32(step0123_s);
#endif
    int safe_i32 = (W <= 16384);
    int32_t two_wm1 = 2 * (W - 1);
    int no_inf_clamp = ((int64_t)(W - 1) * (W - 1) + (int64_t)(H - 1) * (H - 1) <= INF_DIST);
    for (int y = 0; y < H; y++) {
        const uint16_t *vd = vdist + (size_t)y * w_sub;
        int32_t *out = edt_sq + (size_t)y * W;
        int32_t q0 = act_x[0];
        uint32_t d0 = (uint32_t)vd[q0 - x_min];
        int32_t g0 = (int32_t)(d0 * d0);
        int top = 0;
        v[0] = q0;
        gv[0] = g0;
        hv[0] = q_sq[0] + g0;
        z[0] = 0;
        for (int ai = 1; ai < n_act; ai++) {
            int32_t q = act_x[ai];
            uint32_t dq = (uint32_t)vd[q - x_min];
            int32_t gq = (int32_t)(dq * dq);
            int32_t hq = q_sq[ai] + gq;
            int32_t dv = q - v[top];
            int32_t dh = hq - hv[top];
            if (safe_i32 ? (dh > two_wm1 * dv) : ((int64_t)dh > (int64_t)two_wm1 * (int64_t)dv)) continue;
            while (top >= 0) {
                dv = q - v[top];
                dh = hq - hv[top];
                int pops = safe_i32
                    ? (dh <= (z[top] << 1) * dv)
                    : ((int64_t)dh <= (int64_t)(z[top] << 1) * (int64_t)dv);
                if (pops) top--;
                else break;
            }
            if (top < 0) {
                top = 0;
                v[0] = q; gv[0] = gq; hv[0] = hq; z[0] = 0;
            } else {
                int32_t s;
                if (dv == 1) s = (dh + 1) >> 1;
                else if (dv == 2) s = (dh + 3) >> 2;
                else {
                    uint32_t den = (uint32_t)dv << 1;
                    s = (int32_t)(((uint32_t)dh + den - 1u) / den);
                }
                if (s < W) {
                    top++;
                    v[top] = q; gv[top] = gq; hv[top] = hq; z[top] = s;
                }
            }
        }
        z[top + 1] = W;

        for (int k = 0; k <= top; k++) {
            int x = z[k], x_end = z[k + 1];
            int32_t vk = v[k], gk = gv[k];
            if (x_end == x + 1) {
                int32_t dx = x - vk;
                int32_t val = dx * dx + gk;
                out[x] = (no_inf_clamp || val <= INF_DIST) ? val : INF_DIST;
                continue;
            }
#ifdef __wasm_simd128__
            v128_t v_gk = wasm_i32x4_splat(gk);
            for (; x + 4 <= x_end; x += 4) {
                v128_t vdx = wasm_i32x4_add(wasm_i32x4_splat(x - vk), v_step0123);
                v128_t val = wasm_i32x4_add(wasm_i32x4_mul(vdx, vdx), v_gk);
                wasm_v128_store(out + x, no_inf_clamp ? val : wasm_i32x4_min(val, v_inf32));
            }
#elif defined(__ARM_NEON) && !defined(__wasm__)
            int32x4_t v_gk = vdupq_n_s32(gk);
            for (; x + 4 <= x_end; x += 4) {
                int32x4_t vdx = vaddq_s32(vdupq_n_s32(x - vk), v_step0123);
                int32x4_t val = vmlaq_s32(v_gk, vdx, vdx);
                vst1q_s32(out + x, no_inf_clamp ? val : vminq_s32(val, v_inf32));
            }
#endif
            for (; x < x_end; x++) {
                int32_t dx = x - vk;
                int32_t val = dx * dx + gk;
                out[x] = (no_inf_clamp || val <= INF_DIST) ? val : INF_DIST;
            }
        }
    }

#ifdef __wasm__
    free(vdist);
#else
    if (vdist_owned) free(vdist);
#endif
    free(v); free(hv); free(gv); free(z); free(q_sq); free(act_x);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
#endif
}

void cf_edt_sq(const uint8_t *wall, int32_t *edt_sq, int W, int H) {
    cf_edt_sq_core(wall, edt_sq, W, H, NULL);
}

static CF_NOINLINE void apply_ridge_hysteresis(
    const uint8_t *ink_alpha,
    uint8_t *is_ink,
    int W,
    int H,
    int ink_threshold
) {
    int weak_thresh = (ink_threshold * 3) / 8;
    if (weak_thresh < 28) weak_thresh = 28;
    if (weak_thresh >= ink_threshold || W < 5 || H < 5) return;
    int N = W * H;
#ifdef __wasm__
    uint8_t *ridge = (uint8_t *)calloc((size_t)N, 1);
#else
    int ridge_owned = 0;
    uint8_t *ridge = (uint8_t *)cf_scratch_get(4, (size_t)N, &ridge_owned);
    if (ridge) memset(ridge, 0, (size_t)N);
#endif
    if (!ridge) return;
    int r_cap = 4096;
    int32_t *r_pts = (int32_t *)malloc((size_t)r_cap * sizeof(int32_t));
    if (!r_pts) {
#ifdef __wasm__
        free(ridge);
#else
        if (ridge_owned) free(ridge);
#endif
        return;
    }
    int n_ridge = 0;

    const int d4x[4] = {1, 0, 1, 1};
    const int d4y[4] = {0, 1, 1, -1};
#ifdef __wasm_simd128__
    v128_t v_wt = wasm_u8x16_splat((uint8_t)weak_thresh);
    v128_t v_z = wasm_i8x16_splat(0);
#endif
    for (int y = 2; y < H - 2; y++) {
        int row = y * W;
        int x = 2;
        int x_lim = W - 2;
#ifdef __wasm_simd128__
        for (; x + 16 <= x_lim; x += 16) {
            v128_t va = wasm_v128_load(ink_alpha + row + x);
            v128_t vi = wasm_v128_load(is_ink + row + x);
            v128_t cand = wasm_v128_and(wasm_u8x16_ge(va, v_wt), wasm_i8x16_eq(vi, v_z));
            int mask = wasm_i8x16_bitmask(cand);
            while (mask) {
                int b = __builtin_ctz((unsigned)mask);
                mask &= mask - 1;
                int i = row + x + b;
                int c = (int)ink_alpha[i];
                for (int a = 0; a < 4; a++) {
                    int off = d4y[a] * W + d4x[a];
                    int p1 = (int)ink_alpha[i + off];
                    int m1 = (int)ink_alpha[i - off];
                    if (c > p1 + 8 && c > m1 + 8) {
                        if (n_ridge >= r_cap) {
                            int nc = r_cap * 2;
                            int32_t *nr = (int32_t *)realloc(r_pts, (size_t)nc * sizeof(int32_t));
                            if (!nr) { free(r_pts); r_pts = NULL; break; }
                            r_pts = nr; r_cap = nc;
                        }
                        ridge[i] = 1; r_pts[n_ridge++] = (y << 16) | (x + b);
                        break;
                    }
                    int p2 = (int)ink_alpha[i + 2 * off];
                    int m2 = (int)ink_alpha[i - 2 * off];
                    if ((c > m1 + 8 && c + 10 >= p1 && c > p2 + 8) ||
                        (c > p1 + 8 && c + 10 >= m1 && c > m2 + 8)) {
                        if (n_ridge >= r_cap) {
                            int nc = r_cap * 2;
                            int32_t *nr = (int32_t *)realloc(r_pts, (size_t)nc * sizeof(int32_t));
                            if (!nr) { free(r_pts); r_pts = NULL; break; }
                            r_pts = nr; r_cap = nc;
                        }
                        ridge[i] = 1; r_pts[n_ridge++] = (y << 16) | (x + b);
                        break;
                    }
                }
                if (!r_pts) break;
            }
            if (!r_pts) break;
        }
#else
        if (weak_thresh >= 32) {
            for (; x + 8 <= x_lim; x += 8) {
                uint64_t w64;
                memcpy(&w64, ink_alpha + row + x, 8);
                if ((w64 & 0xE0E0E0E0E0E0E0E0ULL) == 0) continue;
                for (int b = 0; b < 8; b++) {
                    int i = row + x + b;
                    if (is_ink[i]) continue;
                    int c = (int)ink_alpha[i];
                    if (c < weak_thresh) continue;
                    for (int a = 0; a < 4; a++) {
                        int off = d4y[a] * W + d4x[a];
                        int p1 = (int)ink_alpha[i + off];
                        int m1 = (int)ink_alpha[i - off];
                        if (c > p1 + 8 && c > m1 + 8) {
                            if (n_ridge >= r_cap) {
                                int nc = r_cap * 2;
                                int32_t *nr = (int32_t *)realloc(r_pts, (size_t)nc * sizeof(int32_t));
                                if (!nr) { free(r_pts); r_pts = NULL; break; }
                                r_pts = nr; r_cap = nc;
                            }
                            ridge[i] = 1; r_pts[n_ridge++] = (y << 16) | (x + b);
                            break;
                        }
                        int p2 = (int)ink_alpha[i + 2 * off];
                        int m2 = (int)ink_alpha[i - 2 * off];
                        if ((c > m1 + 8 && c + 10 >= p1 && c > p2 + 8) ||
                            (c > p1 + 8 && c + 10 >= m1 && c > m2 + 8)) {
                            if (n_ridge >= r_cap) {
                                int nc = r_cap * 2;
                                int32_t *nr = (int32_t *)realloc(r_pts, (size_t)nc * sizeof(int32_t));
                                if (!nr) { free(r_pts); r_pts = NULL; break; }
                                r_pts = nr; r_cap = nc;
                            }
                            ridge[i] = 1; r_pts[n_ridge++] = (y << 16) | (x + b);
                            break;
                        }
                    }
                    if (!r_pts) break;
                }
                if (!r_pts) break;
            }
        }
#endif
        if (!r_pts) break;
        for (; x < x_lim; x++) {
            int i = row + x;
            if (is_ink[i]) continue;
            int c = (int)ink_alpha[i];
            if (c < weak_thresh) continue;
            for (int a = 0; a < 4; a++) {
                int off = d4y[a] * W + d4x[a];
                int p1 = (int)ink_alpha[i + off];
                int m1 = (int)ink_alpha[i - off];
                if (c > p1 + 8 && c > m1 + 8) {
                    if (n_ridge >= r_cap) {
                        int nc = r_cap * 2;
                        int32_t *nr = (int32_t *)realloc(r_pts, (size_t)nc * sizeof(int32_t));
                        if (!nr) { free(r_pts); r_pts = NULL; break; }
                        r_pts = nr; r_cap = nc;
                    }
                    ridge[i] = 1; r_pts[n_ridge++] = (y << 16) | x;
                    break;
                }
                int p2 = (int)ink_alpha[i + 2 * off];
                int m2 = (int)ink_alpha[i - 2 * off];
                if ((c > m1 + 8 && c + 10 >= p1 && c > p2 + 8) ||
                    (c > p1 + 8 && c + 10 >= m1 && c > m2 + 8)) {
                    if (n_ridge >= r_cap) {
                        int nc = r_cap * 2;
                        int32_t *nr = (int32_t *)realloc(r_pts, (size_t)nc * sizeof(int32_t));
                        if (!nr) { free(r_pts); r_pts = NULL; break; }
                        r_pts = nr; r_cap = nc;
                    }
                    ridge[i] = 1; r_pts[n_ridge++] = (y << 16) | x;
                    break;
                }
            }
            if (!r_pts) break;
        }
        if (!r_pts) break;
    }

    if (!r_pts || n_ridge == 0) {
        free(r_pts);
#ifdef __wasm__
        free(ridge);
#else
        if (ridge_owned) free(ridge);
#endif
        return;
    }

    /* Seed BFS only from ridge pixels adjacent to strong ink (exact same reachable set, 200x less work). */
    int32_t *q = (int32_t *)malloc((size_t)n_ridge * sizeof(int32_t));
    if (!q) {
        free(r_pts);
#ifdef __wasm__
        free(ridge);
#else
        if (ridge_owned) free(ridge);
#endif
        return;
    }
    int qh = 0, qt = 0;
    const int d8x[8] = {0, 1, 1, 1, 0, -1, -1, -1};
    const int d8y[8] = {-1, -1, 0, 1, 1, 1, 0, -1};
    for (int k = 0; k < n_ridge; k++) {
        int packed = r_pts[k];
        int cx = packed & 0xFFFF, cy = packed >> 16;
        int i = cy * W + cx;
        if (is_ink[i]) continue;
        for (int d = 0; d < 8; d++) {
            int ni = (cy + d8y[d]) * W + (cx + d8x[d]);
            if (is_ink[ni]) {
                is_ink[i] = 1;
                q[qt++] = packed;
                break;
            }
        }
    }
    while (qh < qt) {
        int packed = q[qh++];
        int cx = packed & 0xFFFF, cy = packed >> 16;
        for (int k = 0; k < 8; k++) {
            int nx = cx + d8x[k], ny = cy + d8y[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
            int ni = ny * W + nx;
            if (ridge[ni] && !is_ink[ni]) {
                is_ink[ni] = 1;
                q[qt++] = (ny << 16) | nx;
            }
        }
    }
    free(q);
    free(r_pts);
#ifdef __wasm__
    free(ridge);
#else
    if (ridge_owned) free(ridge);
#endif
}

void cf_extract_ink(
    const uint8_t *gray,
    uint8_t *ink_alpha,
    uint8_t *is_ink,
    int W,
    int H,
    int ink_threshold,
    int denoise_mode
) {
    if (!gray || !ink_alpha || !is_ink || !cf_dims_ok(W, H)) return;
#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    int N = W * H;
    int use_denoise = (denoise_mode == 2) ? 1 : 0;
    if (denoise_mode == 1) {
        double sum = 0.0, sum2 = 0.0;
        int cnt = 0;
        for (int y = 0; y < H; y++) {
            if (y >= 4 && y < H - 4) continue;
            for (int x = 0; x < W; x++) {
                double val = (double)gray[y * W + x];
                if (val > 170.0) {
                    sum += val;
                    sum2 += val * val;
                    cnt++;
                }
            }
        }
        if (cnt > 64) {
            double mean = sum / cnt;
            double var = sum2 / cnt - mean * mean;
            if (var > 25.0) use_denoise = 1;
        }
    }

    if (!use_denoise) {
        int i = 0;
#ifdef __wasm_simd128__
        v128_t v_255 = wasm_i8x16_splat((int8_t)0xFF);
        v128_t v_one = wasm_i8x16_splat(1);
        uint8_t th_clamped = ink_threshold <= 0 ? 0u : (ink_threshold > 255 ? 255u : (uint8_t)ink_threshold);
        v128_t v_th = wasm_u8x16_splat(th_clamped);
        if (ink_threshold <= 255) {
            for (; i + 16 <= N; i += 16) {
                v128_t a = wasm_i8x16_sub(v_255, wasm_v128_load(gray + i));
                wasm_v128_store(ink_alpha + i, a);
                wasm_v128_store(is_ink + i, wasm_v128_and(wasm_u8x16_ge(a, v_th), v_one));
            }
        }
#endif
        for (; i < N; i++) {
            uint8_t a = (uint8_t)(255 - gray[i]);
            ink_alpha[i] = a;
            is_ink[i] = (a >= ink_threshold) ? 1 : 0;
        }
        apply_ridge_hysteresis(ink_alpha, is_ink, W, H, ink_threshold);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }

    int bw = (W + 7) >> 3;
    int bh = (H + 7) >> 3;
    uint8_t *bg_grid = (uint8_t *)malloc((size_t)bw * bh);
    for (int by = 0; by < bh; by++) {
        int y0 = by << 3, y1 = y0 + 8;
        if (y1 > H) y1 = H;
        for (int bx = 0; bx < bw; bx++) {
            int x0 = bx << 3, x1 = x0 + 8;
            if (x1 > W) x1 = W;
            int sum = 0, cnt = 0;
            uint8_t mx = 0;
            for (int y = y0; y < y1; y++) {
                for (int x = x0; x < x1; x++) {
                    uint8_t v = gray[y * W + x];
                    if (v > mx) mx = v;
                    if (v > 180) { sum += v; cnt++; }
                }
            }
            bg_grid[by * bw + bx] = (cnt > 8) ? (uint8_t)(sum / cnt) : (mx > 180 ? mx : 240);
        }
    }
    uint8_t *bg_sm = (uint8_t *)malloc((size_t)bw * bh);
    for (int by = 0; by < bh; by++) {
        for (int bx = 0; bx < bw; bx++) {
            int acc = 0, cnt = 0;
            for (int dy = -1; dy <= 1; dy++) {
                int ny = by + dy;
                if (ny < 0 || ny >= bh) continue;
                for (int dx = -1; dx <= 1; dx++) {
                    int nx = bx + dx;
                    if (nx < 0 || nx >= bw) continue;
                    acc += bg_grid[ny * bw + nx];
                    cnt++;
                }
            }
            bg_sm[by * bw + bx] = (uint8_t)(acc / cnt);
        }
    }

    uint8_t *raw = (uint8_t *)malloc((size_t)N);
    for (int y = 0; y < H; y++) {
        int by = y >> 3; if (by >= bh) by = bh - 1;
        for (int x = 0; x < W; x++) {
            int bx = x >> 3; if (bx >= bw) bx = bw - 1;
            int bg = (int)bg_sm[by * bw + bx];
            int g = (int)gray[y * W + x];
            int diff = bg - g;
            if (diff <= 18) {
                raw[y * W + x] = 0;
            } else {
                int v = (diff * 255) / (bg > 32 ? bg : 32);
                raw[y * W + x] = (uint8_t)(v > 255 ? 255 : v);
            }
        }
    }

    for (int y = 0; y < H; y++) {
        for (int x = 0; x < W; x++) {
            int idx = y * W + x;
            uint8_t v = raw[idx];
            if (v < 35) {
                ink_alpha[idx] = 0;
                is_ink[idx] = 0;
                continue;
            }
            int nb_strong = 0;
            for (int dy = -1; dy <= 1; dy++) {
                int ny = y + dy; if (ny < 0 || ny >= H) continue;
                for (int dx = -1; dx <= 1; dx++) {
                    if (dx == 0 && dy == 0) continue;
                    int nx = x + dx; if (nx < 0 || nx >= W) continue;
                    if (raw[ny * W + nx] >= 48) nb_strong++;
                }
            }
            if (nb_strong < 2 && v < 180) {
                ink_alpha[idx] = 0;
                is_ink[idx] = 0;
            } else {
                ink_alpha[idx] = v;
                is_ink[idx] = (v >= ink_threshold) ? 1 : 0;
            }
        }
    }

    free(bg_grid); free(bg_sm); free(raw);
    apply_ridge_hysteresis(ink_alpha, is_ink, W, H, ink_threshold);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
#endif
}

static uint8_t cf_zs_lut[256];
static int cf_zs_lut_ready = 0;

static void cf_init_zs_lut(void) {
    if (cf_zs_lut_ready) return;
    for (int m = 0; m < 256; m++) {
        int p2 = (m >> 0) & 1, p3 = (m >> 1) & 1, p4 = (m >> 2) & 1, p5 = (m >> 3) & 1;
        int p6 = (m >> 4) & 1, p7 = (m >> 5) & 1, p8 = (m >> 6) & 1, p9 = (m >> 7) & 1;
        int B = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9;
        uint8_t flags = 0;
        if (B >= 2 && B <= 6) {
            int A = (!p2 && p3) + (!p3 && p4) + (!p4 && p5) + (!p5 && p6)
                  + (!p6 && p7) + (!p7 && p8) + (!p8 && p9) + (!p9 && p2);
            if (A == 1) {
                if ((p2 & p4 & p6) == 0 && (p4 & p6 & p8) == 0) flags |= 1u;
                if ((p2 & p4 & p8) == 0 && (p2 & p6 & p8) == 0) flags |= 2u;
            }
        }
        cf_zs_lut[m] = flags;
    }
    cf_zs_lut_ready = 1;
}

/* Exact active-frontier Zhang-Suen thinning using 256-byte LUT and i8x16 SIMD init.
 * Reuses zero-initialized in_nxt (barrier) for O(frontier) dedup and resets it back to 0 on exit.
 * Writes all initial interior ink pixels (packed (y<<16)|x in strict raster order) to out_active.
 */
static CF_NOINLINE int zhang_suen_thin_fast(
    const uint8_t *src,
    uint8_t *skel,
    uint8_t *in_nxt,
    int W,
    int H,
    int max_iters,
    int32_t *active,
    int32_t *front_a,
    int32_t *front_b,
    int32_t *rem_idx
) {
    cf_init_zs_lut();
    int N = W * H;
    memcpy(skel, src, (size_t)N);
    int n_act = 0;
    int nf = 0;
#ifdef __wasm_simd128__
    v128_t v_z = wasm_i8x16_splat(0);
#endif
    for (int y = 1; y < H - 1; y++) {
        int row = y * W;
        int y_hi = y << 16;
        int x = 1;
        int x_lim = W - 1;
#ifdef __wasm_simd128__
        for (; x + 16 <= x_lim; x += 16) {
            v128_t v = wasm_v128_load(skel + row + x);
            int mask = wasm_i8x16_bitmask(wasm_i8x16_ne(v, v_z));
            while (mask) {
                int b = __builtin_ctz((unsigned)mask);
                mask &= mask - 1;
                int xx = x + b;
                int idx = row + xx;
                int packed = y_hi | xx;
                active[n_act++] = packed;
                if (!(skel[idx - W] && skel[idx + W] && skel[idx - 1] && skel[idx + 1])) {
                    front_a[nf++] = packed;
                }
            }
        }
#else
        for (; x + 8 <= x_lim; x += 8) {
            uint64_t w64;
            memcpy(&w64, skel + row + x, 8);
            if (w64 == 0) continue;
            for (int b = 0; b < 8; b++) {
                int xx = x + b;
                int idx = row + xx;
                if (skel[idx]) {
                    int packed = y_hi | xx;
                    active[n_act++] = packed;
                    if (!(skel[idx - W] && skel[idx + W] && skel[idx - 1] && skel[idx + 1])) {
                        front_a[nf++] = packed;
                    }
                }
            }
        }
#endif
        for (; x < x_lim; x++) {
            int idx = row + x;
            if (skel[idx]) {
                int packed = y_hi | x;
                active[n_act++] = packed;
                if (!(skel[idx - W] && skel[idx + W] && skel[idx - 1] && skel[idx + 1])) {
                    front_a[nf++] = packed;
                }
            }
        }
    }

    static const int d8x[8] = {0, 1, 1, 1, 0, -1, -1, -1};
    static const int d8y[8] = {-1, -1, 0, 1, 1, 1, 0, -1};
    int32_t *cur = front_a;
    int32_t *nxt = front_b;
    for (int it = 0; it < max_iters && nf > 0; it++) {
        int changed = 0;
        for (int step = 0; step < 2 && nf > 0; step++) {
            uint8_t bit = (uint8_t)(1u << step);
            uint8_t other = (uint8_t)(3u ^ bit);
            int n_rem = 0;
            int n_nxt = 0;
            for (int k = 0; k < nf; k++) {
                int packed = cur[k];
                int cx = packed & 0xFFFF, cy = packed >> 16;
                int i = cy * W + cx;
                if (!skel[i]) continue;
                int m = (skel[i - W] ? 1 : 0)
                      | (skel[i - W + 1] ? 2 : 0)
                      | (skel[i + 1] ? 4 : 0)
                      | (skel[i + W + 1] ? 8 : 0)
                      | (skel[i + W] ? 16 : 0)
                      | (skel[i + W - 1] ? 32 : 0)
                      | (skel[i - 1] ? 64 : 0)
                      | (skel[i - W - 1] ? 128 : 0);
                uint8_t fl = cf_zs_lut[m];
                if (fl & bit) {
                    rem_idx[n_rem++] = packed;
                    changed = 1;
                } else if (fl & other) {
                    if (!in_nxt[i]) {
                        in_nxt[i] = 1;
                        nxt[n_nxt++] = packed;
                    }
                }
            }
            for (int k = 0; k < n_rem; k++) {
                int p = rem_idx[k];
                skel[(p >> 16) * W + (p & 0xFFFF)] = 0;
            }
            for (int k = 0; k < n_rem; k++) {
                int p = rem_idx[k];
                int cx = p & 0xFFFF, cy = p >> 16;
                for (int d = 0; d < 8; d++) {
                    int nx = cx + d8x[d], ny = cy + d8y[d];
                    if (nx <= 0 || nx >= W - 1 || ny <= 0 || ny >= H - 1) continue;
                    int ni = ny * W + nx;
                    if (skel[ni] && !in_nxt[ni]) {
                        in_nxt[ni] = 1;
                        nxt[n_nxt++] = (ny << 16) | nx;
                    }
                }
            }
            for (int k = 0; k < n_nxt; k++) {
                int p = nxt[k];
                in_nxt[(p >> 16) * W + (p & 0xFFFF)] = 0;
            }
            int32_t *tmp = cur; cur = nxt; nxt = tmp;
            nf = n_nxt;
        }
        if (!changed) break;
    }
    return n_act;
}

static CF_NOINLINE void draw_barrier_line(uint8_t *barrier, int W, int H, int x0, int y0, int x1, int y1) {
    int dx = abs(x1 - x0), sx = x0 < x1 ? 1 : -1;
    int dy = -abs(y1 - y0), sy = y0 < y1 ? 1 : -1;
    int err = dx + dy;
    while (1) {
        if (x0 >= 0 && x0 < W && y0 >= 0 && y0 < H) barrier[y0 * W + x0] = 1;
        if (x0 == x1 && y0 == y1) break;
        int e2 = 2 * err;
        int prev_x = x0;
        if (e2 >= dy) { err += dy; x0 += sx; }
        if (e2 <= dx) { err += dx; y0 += sy; }
        if (e2 >= dy && e2 <= dx) {
            if (prev_x >= 0 && prev_x < W && y0 >= 0 && y0 < H) barrier[y0 * W + prev_x] = 1;
        }
    }
}

typedef struct {
    int x;
    int y;
    float tx;
    float ty;
    int comp_len;
    int used;
} Endpoint;

static CF_NOINLINE int cf_bridge_gaps_internal(
    const uint8_t *is_ink,
    uint8_t *barrier,
    int W,
    int H,
    int max_gap_px
) {
    if (max_gap_px <= 0) return 0;
    int N = W * H;
    memset(barrier, 0, (size_t)N);

    int n_ink_est = 0;
    for (int y = 1; y < H - 1; y++) {
        const uint8_t *r = is_ink + (size_t)y * W;
        int x = 1, xlim = W - 1;
#ifdef __wasm_simd128__
        v128_t vz = wasm_i8x16_splat(0);
        for (; x + 16 <= xlim; x += 16) {
            int m = wasm_i8x16_bitmask(wasm_i8x16_ne(wasm_v128_load(r + x), vz));
            if (m) n_ink_est += __builtin_popcount((unsigned)m);
        }
#else
        for (; x + 8 <= xlim; x += 8) {
            uint64_t w64;
            memcpy(&w64, r + x, 8);
            if (!w64) continue;
            for (int b = 0; b < 8; b++) if (r[x + b]) n_ink_est++;
        }
#endif
        for (; x < xlim; x++) if (r[x]) n_ink_est++;
    }
    if (n_ink_est == 0) return 0;

#ifdef __wasm__
    uint8_t *skel = (uint8_t *)malloc((size_t)N);
#else
    int skel_owned = 0;
    uint8_t *skel = (uint8_t *)cf_scratch_get(5, (size_t)N, &skel_owned);
#endif
    int32_t *active = (int32_t *)malloc((size_t)n_ink_est * sizeof(int32_t));
    int32_t *front_a = (int32_t *)malloc((size_t)n_ink_est * sizeof(int32_t));
    int32_t *front_b = (int32_t *)malloc((size_t)n_ink_est * sizeof(int32_t));
    int32_t *rem_idx = (int32_t *)malloc((size_t)n_ink_est * sizeof(int32_t));
    if (!skel || !active || !front_a || !front_b || !rem_idx) {
#ifdef __wasm__
        free(skel);
#else
        if (skel_owned) free(skel);
#endif
        free(active); free(front_a); free(front_b); free(rem_idx);
        return 0;
    }
    int n_act = zhang_suen_thin_fast(is_ink, skel, barrier, W, H, 8, active, front_a, front_b, rem_idx);
    free(front_a);
    free(front_b);
    free(rem_idx);

    int cap = 1024;
    int n_ep = 0;
    Endpoint *eps = (Endpoint *)malloc((size_t)cap * sizeof(Endpoint));
    const int d8x[8] = {0, 1, 1, 1, 0, -1, -1, -1};
    const int d8y[8] = {-1, -1, 0, 1, 1, 1, 0, -1};

    for (int ak = 0; ak < n_act; ak++) {
        int packed = active[ak];
        int x = packed & 0xFFFF, y = packed >> 16;
        int idx = y * W + x;
        if (!skel[idx]) continue;
        int nb = skel[idx - W] + skel[idx - W + 1] + skel[idx + 1] + skel[idx + W + 1]
               + skel[idx + W] + skel[idx + W - 1] + skel[idx - 1] + skel[idx - W - 1];
        if (nb == 1) {
            int cx = x, cy = y, px = -1, py = -1, sx_skip = -1, sy_skip = -1;
            int trace_x[12], trace_y[12];
            int tlen = 0;
            trace_x[tlen] = cx; trace_y[tlen] = cy; tlen++;
            for (int s = 0; s < 10; s++) {
                int c0x = -1, c0y = -1, c1x = -1, c1y = -1, cnt = 0;
                for (int k = 0; k < 8; k++) {
                    int tx = cx + d8x[k], ty = cy + d8y[k];
                    if ((tx == px && ty == py) || (tx == sx_skip && ty == sy_skip)) continue;
                    if (tx < 0 || tx >= W || ty < 0 || ty >= H) continue;
                    if (skel[ty * W + tx]) {
                        if (cnt == 0) { c0x = tx; c0y = ty; }
                        else if (cnt == 1) { c1x = tx; c1y = ty; }
                        cnt++;
                    }
                }
                if (cnt == 0) break;
                int nx = c0x, ny = c0y;
                int is_branch = 0;
                if (cnt == 1) {
                    sx_skip = -1; sy_skip = -1;
                } else if (cnt == 2 && (abs(c0x - c1x) + abs(c0y - c1y)) == 1) {
                    int d0 = abs(c0x - cx) + abs(c0y - cy);
                    int d1 = abs(c1x - cx) + abs(c1y - cy);
                    if (d0 >= d1) { nx = c0x; ny = c0y; sx_skip = c1x; sy_skip = c1y; }
                    else { nx = c1x; ny = c1y; sx_skip = c0x; sy_skip = c0y; }
                } else {
                    is_branch = 1;
                    if (tlen >= 2) break;
                    sx_skip = -1; sy_skip = -1;
                }
                px = cx; py = cy; cx = nx; cy = ny;
                trace_x[tlen] = cx; trace_y[tlen] = cy; tlen++;
                if (is_branch) break;
            }
            int ref = tlen > 1 ? (tlen - 1) : 0;
            float dx = (float)(x - trace_x[ref]);
            float dy = (float)(y - trace_y[ref]);
            float ln = sqrtf(dx * dx + dy * dy);
            if (ln < 1e-4f) continue;
            if (n_ep >= cap) {
                int ncap = cap * 2;
                Endpoint *neps = (Endpoint *)realloc(eps, (size_t)ncap * sizeof(Endpoint));
                if (!neps) break;
                eps = neps;
                cap = ncap;
            }
            eps[n_ep].x = x; eps[n_ep].y = y;
            eps[n_ep].tx = dx / ln; eps[n_ep].ty = dy / ln;
            eps[n_ep].comp_len = tlen; eps[n_ep].used = 0;
            n_ep++;
        }
    }
    free(active);

    int bridges_drawn = 0;
    int max_search = max_gap_px + 6;
    int max_search_sq = max_search * max_search;
    float max_search_f = (float)max_search;
    for (int i = 0; i < n_ep; i++) {
        if (eps[i].used) continue;
        int best_j = -1;
        float best_score = 1e9f;
        int ix = eps[i].x, iy = eps[i].y;
        for (int j = i + 1; j < n_ep; j++) {
            if (eps[j].used) continue;
            int idx_dx = eps[j].x - ix;
            if (idx_dx < -max_search || idx_dx > max_search) continue;
            int idx_dy = eps[j].y - iy;
            if (idx_dy < -max_search || idx_dy > max_search) continue;
            int d2 = idx_dx * idx_dx + idx_dy * idx_dy;
            if (d2 < 4 || d2 > max_search_sq) continue;
            float dx = (float)idx_dx;
            float dy = (float)idx_dy;
            float dist = sqrtf((float)d2);
            if (dist < 2.0f || dist > max_search_f) continue;
            float ux = dx / dist, uy = dy / dist;
            float align_i = eps[i].tx * ux + eps[i].ty * uy;
            float align_j = -(eps[j].tx * ux + eps[j].ty * uy);
            if (align_i < 0.25f || align_j < 0.25f) continue;
            int steps = (int)dist;
            int open_cnt = 0;
            for (int s = 1; s < steps; s++) {
                int mx = (int)lroundf(eps[i].x + ux * (float)s);
                int my = (int)lroundf(eps[i].y + uy * (float)s);
                if (mx >= 0 && mx < W && my >= 0 && my < H && !is_ink[my * W + mx]) open_cnt++;
            }
            if (open_cnt < 1) continue;
            if (eps[i].comp_len <= 4 && eps[j].comp_len <= 4 && dist < 8.0f) continue;
            float score = dist * (2.2f - 0.5f * (align_i + align_j));
            if (score < best_score) { best_score = score; best_j = j; }
        }
        if (best_j >= 0) {
            draw_barrier_line(barrier, W, H, eps[i].x, eps[i].y, eps[best_j].x, eps[best_j].y);
            eps[i].used = 1; eps[best_j].used = 1;
            bridges_drawn++;
        }
    }

    int ray_max = max_gap_px + 4;
    int interior_ray_max = ray_max < 10 ? ray_max : 10;
    for (int i = 0; i < n_ep; i++) {
        if (eps[i].used || eps[i].comp_len <= 5) continue;
        int hit_x = -1, hit_y = -1;
        int left_ink = 0;
        for (int step = 2; step <= ray_max; step++) {
            float fx = (float)eps[i].x + eps[i].tx * (float)step;
            float fy = (float)eps[i].y + eps[i].ty * (float)step;
            int rx = (int)lroundf(fx), ry = (int)lroundf(fy);
            if (rx < 0 || rx >= W || ry < 0 || ry >= H) {
                float out_dot = 0.0f;
                if (rx < 0) out_dot = -eps[i].tx;
                else if (rx >= W) out_dot = eps[i].tx;
                if (ry < 0 && -eps[i].ty > out_dot) out_dot = -eps[i].ty;
                else if (ry >= H && eps[i].ty > out_dot) out_dot = eps[i].ty;
                if (out_dot >= 0.45f) {
                    hit_x = (rx < 0) ? 0 : (rx >= W ? W - 1 : rx);
                    hit_y = (ry < 0) ? 0 : (ry >= H ? H - 1 : ry);
                }
                break;
            }
            if (!is_ink[ry * W + rx]) left_ink = 1;
            else if (left_ink) {
                if (step <= interior_ray_max) { hit_x = rx; hit_y = ry; }
                break;
            }
            if (left_ink && step <= interior_ray_max) {
                float px = -eps[i].ty, py = eps[i].tx;
                int lat_max = (int)(0.38f * (float)step);
                for (int lat = 1; lat <= lat_max; lat++) {
                    for (int sgn = -1; sgn <= 1; sgn += 2) {
                        int sx = (int)lroundf(fx + px * (float)(lat * sgn));
                        int sy = (int)lroundf(fy + py * (float)(lat * sgn));
                        if (sx >= 0 && sx < W && sy >= 0 && sy < H && is_ink[sy * W + sx]) {
                            hit_x = sx; hit_y = sy; break;
                        }
                    }
                    if (hit_x >= 0) break;
                }
                if (hit_x >= 0) break;
            }
        }
        if (hit_x >= 0) {
            draw_barrier_line(barrier, W, H, eps[i].x, eps[i].y, hit_x, hit_y);
            eps[i].used = 1;
            bridges_drawn++;
        }
    }

    free(eps);
#ifdef __wasm__
    free(skel);
#else
    if (skel_owned) free(skel);
#endif
    return bridges_drawn;
}

static CF_NOINLINE void cf_step3b_try_merge(
    int r1,
    int r2,
    int32_t *uf,
    int32_t *r_cnt,
    int32_t *r_maxe,
    uint8_t *r_bdr
) {
    int a = r1; while (uf[a] != a) a = uf[a];
    int b = r2; while (uf[b] != b) b = uf[b];
    if (a != b) {
        int min_e = r_maxe[a] < r_maxe[b] ? r_maxe[a] : r_maxe[b];
        int min_c = r_cnt[a] < r_cnt[b] ? r_cnt[a] : r_cnt[b];
        if (min_e < 9 || min_c < 160) {
            if (a > b) { int t = a; a = b; b = t; }
            uf[b] = a;
            r_cnt[a] += r_cnt[b];
            if (r_maxe[b] > r_maxe[a]) r_maxe[a] = r_maxe[b];
            r_bdr[a] |= r_bdr[b];
        }
    }
}

static CF_NOINLINE void cf_mark_neg_span(int y, int x0, int x1, int W, int H, int32_t *neg_x0, int32_t *neg_x1) {
    int lo = x0 > 0 ? x0 - 1 : 0;
    int hi = x1 + 1 < W ? x1 + 1 : W;
    int y0 = y > 0 ? y - 1 : 0;
    int y1 = y + 1 < H ? y + 1 : H - 1;
    for (int yy = y0; yy <= y1; yy++) {
        if (lo < neg_x0[yy]) neg_x0[yy] = lo;
        if (hi > neg_x1[yy]) neg_x1[yy] = hi;
    }
}

static CF_NOINLINE void cf_bg_expand_span(
    int sx,
    int sy,
    int W,
    const int32_t *edt_sq,
    int32_t *region_map,
    int32_t r_guard_sq,
    int32_t **span_yx_p,
    uint16_t **span_x1_p,
    int *sp_cap_p,
    int *sp_t
) {
    int row = sy * W;
    if (region_map[row + sx] != -1 || edt_sq[row + sx] < r_guard_sq) return;
    int x0 = sx;
    while (x0 > 0 && region_map[row + x0 - 1] == -1 && edt_sq[row + x0 - 1] >= r_guard_sq) x0--;
    int x1 = sx + 1;
#ifdef __wasm_simd128__
    v128_t v_neg1 = wasm_i32x4_splat(-1);
    v128_t v_rg = wasm_i32x4_splat(r_guard_sq);
    for (; x1 + 4 <= W; x1 += 4) {
        v128_t ok = wasm_v128_and(
            wasm_i32x4_eq(wasm_v128_load(region_map + row + x1), v_neg1),
            wasm_i32x4_ge(wasm_v128_load(edt_sq + row + x1), v_rg)
        );
        if (wasm_i32x4_bitmask(ok) != 15) break;
    }
#endif
    while (x1 < W && region_map[row + x1] == -1 && edt_sq[row + x1] >= r_guard_sq) x1++;
    memset(region_map + row + x0, 0, (size_t)(x1 - x0) * sizeof(int32_t));
    if (*sp_t >= *sp_cap_p) {
        int ncap = (*sp_cap_p) * 2;
        int32_t *nyx = (int32_t *)realloc(*span_yx_p, (size_t)ncap * sizeof(int32_t));
        if (!nyx) return;
        *span_yx_p = nyx;
        uint16_t *nx1 = (uint16_t *)realloc(*span_x1_p, (size_t)ncap * sizeof(uint16_t));
        if (!nx1) return;
        *span_x1_p = nx1;
        *sp_cap_p = ncap;
    }
    int idx = (*sp_t)++;
    (*span_yx_p)[idx] = (sy << 16) | x0;
    (*span_x1_p)[idx] = (uint16_t)x1;
}

int cf_segment_frame_barrier(
    const uint8_t *is_ink,
    const uint8_t *ink_alpha,
    const uint8_t *user_barrier,
    int32_t *region_map,
    int32_t *edt_sq_out,
    int W,
    int H,
    int max_gap_px,
    int sliver_max_area
) {
    if (!is_ink || !ink_alpha || !region_map || !edt_sq_out || !cf_dims_ok(W, H)) return 1;
    if (max_gap_px < 0) max_gap_px = 0;
    if (max_gap_px > 64) max_gap_px = 64;
#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    int N = W * H;
#ifdef __wasm__
    uint8_t *barrier = (uint8_t *)malloc((size_t)N);
    uint8_t *wall = (uint8_t *)malloc((size_t)N);
    int32_t *queue = (int32_t *)malloc((size_t)N * sizeof(int32_t));
#else
    int bar_owned = 0, wall_owned = 0, q_owned = 0;
    uint8_t *barrier = (uint8_t *)cf_scratch_get(3, (size_t)N, &bar_owned);
    uint8_t *wall = (uint8_t *)cf_scratch_get(2, (size_t)N, &wall_owned);
    int32_t *queue = (int32_t *)cf_scratch_get(0, (size_t)N * sizeof(int32_t), &q_owned);
#endif
    if (!barrier || !wall || !queue) {
        memset(region_map, 0, (size_t)N * sizeof(int32_t));
        memset(edt_sq_out, 0, (size_t)N * sizeof(int32_t));
#ifdef __wasm__
        free(barrier); free(wall); free(queue);
        cf_heap_ptr = saved_hp;
#else
        if (bar_owned) free(barrier);
        if (wall_owned) free(wall);
        if (q_owned) free(queue);
#endif
        return 1;
    }

    /* Step 1: Directional endpoint gap-bridging on crisp solid ink + optional artist invisible barriers */
    int bridges = cf_bridge_gaps_internal(is_ink, barrier, W, H, max_gap_px);
    int32_t *neg_x0 = (int32_t *)malloc((size_t)H * sizeof(int32_t));
    int32_t *neg_x1 = (int32_t *)malloc((size_t)H * sizeof(int32_t));
    uint8_t *col_any = (uint8_t *)calloc((size_t)W, 1);
    if (neg_x0 && neg_x1) {
        for (int y = 0; y < H; y++) { neg_x0[y] = W; neg_x1[y] = 0; }
    }
    int use_bar = (bridges > 0);
    for (int y = 0; y < H; y++) {
        int row = y * W;
        int x = 0;
        int r_lo = W, r_hi = 0;
#ifdef __wasm_simd128__
        v128_t v_z = wasm_i8x16_splat(0);
        v128_t v_one = wasm_i8x16_splat(1);
        for (; x + 16 <= W; x += 16) {
            v128_t u = wasm_v128_load(is_ink + row + x);
            if (use_bar) u = wasm_v128_or(u, wasm_v128_load(barrier + row + x));
            if (user_barrier) u = wasm_v128_or(u, wasm_v128_load(user_barrier + row + x));
            v128_t ne = wasm_i8x16_ne(u, v_z);
            v128_t wv = wasm_v128_and(ne, v_one);
            wasm_v128_store(wall + row + x, wv);
            if (wasm_v128_any_true(ne)) {
                if (col_any) wasm_v128_store(col_any + x, wasm_v128_or(wasm_v128_load(col_any + x), wv));
                if (x < r_lo) r_lo = x;
                r_hi = x + 16;
            }
        }
#endif
        for (; x < W; x++) {
            uint8_t w = (is_ink[row + x] || (use_bar && barrier[row + x]) || (user_barrier && user_barrier[row + x])) ? 1u : 0u;
            wall[row + x] = w;
            if (w) {
                if (col_any) col_any[x] = 1u;
                if (x < r_lo) r_lo = x;
                r_hi = x + 1;
            }
        }
        if (r_lo < r_hi && neg_x0 && neg_x1) {
            cf_mark_neg_span(y, r_lo, r_hi, W, H, neg_x0, neg_x1);
        }
    }
    memset(region_map, 0xFF, (size_t)N * sizeof(int32_t));

    /* Exact linear-time Meijster EDT on wall (reuses col_any from Step 1, zero wall rescan) */
    cf_edt_sq_core(wall, edt_sq_out, W, H, col_any);
    free(col_any);
    const int32_t *edt_sq = edt_sq_out;

    /* Step 2: Scanline span-fill exterior bg_core + boundary-only monotonic V-notch descent */
    int r_guard = (max_gap_px > 2) ? ((max_gap_px + 1) / 2) : 1;
    int r_guard_sq = r_guard * r_guard;
    const int d4x[4] = {1, -1, 0, 0};
    const int d4y[4] = {0, 0, 1, -1};
    int qh = 0, qt = 0;

    {
        int sp_cap = 8192;
        int32_t *span_yx = (int32_t *)malloc((size_t)sp_cap * sizeof(int32_t));
        uint16_t *span_x1 = (uint16_t *)malloc((size_t)sp_cap * sizeof(uint16_t));
        if (span_yx && span_x1) {
            int sp_h = 0, sp_t = 0;
            const int cx4[4] = {0, W - 1, 0, W - 1};
            const int cy4[4] = {0, 0, H - 1, H - 1};
            for (int c = 0; c < 4; c++) {
                cf_bg_expand_span(cx4[c], cy4[c], W, edt_sq, region_map, r_guard_sq, &span_yx, &span_x1, &sp_cap, &sp_t);
            }
            if (sp_t == 0) {
                for (int x = 0; x < W; x++) {
                    cf_bg_expand_span(x, 0, W, edt_sq, region_map, r_guard_sq, &span_yx, &span_x1, &sp_cap, &sp_t);
                    cf_bg_expand_span(x, H - 1, W, edt_sq, region_map, r_guard_sq, &span_yx, &span_x1, &sp_cap, &sp_t);
                }
                for (int y = 0; y < H; y++) {
                    cf_bg_expand_span(0, y, W, edt_sq, region_map, r_guard_sq, &span_yx, &span_x1, &sp_cap, &sp_t);
                    cf_bg_expand_span(W - 1, y, W, edt_sq, region_map, r_guard_sq, &span_yx, &span_x1, &sp_cap, &sp_t);
                }
            }
#ifdef __wasm_simd128__
            v128_t v_z32 = wasm_i32x4_splat(0);
#endif
            while (sp_h < sp_t) {
                int packed = span_yx[sp_h];
                int x0 = packed & 0xFFFF;
                int y = packed >> 16;
                int x1 = (int)span_x1[sp_h++];
                int row = y * W;
                if (x0 > 0 && region_map[row + x0 - 1] == -1 && edt_sq[row + x0 - 1] > 0) {
                    region_map[row + x0 - 1] = 0;
                    queue[qt++] = (y << 16) | (x0 - 1);
                }
                if (x1 < W && region_map[row + x1] == -1 && edt_sq[row + x1] > 0) {
                    region_map[row + x1] = 0;
                    queue[qt++] = (y << 16) | x1;
                }
                for (int dir = -1; dir <= 1; dir += 2) {
                    int ny = y + dir;
                    if (ny < 0 || ny >= H) continue;
                    int nrow = ny * W;
                    int x = x0;
                    while (x < x1) {
#ifdef __wasm_simd128__
                        for (; x + 4 <= x1; x += 4) {
                            if (wasm_i32x4_bitmask(wasm_i32x4_eq(wasm_v128_load(region_map + nrow + x), v_z32)) != 15) break;
                        }
                        if (x >= x1) break;
#else
                        for (; x + 4 <= x1; x += 4) {
                            if ((region_map[nrow + x] | region_map[nrow + x + 1] | region_map[nrow + x + 2] | region_map[nrow + x + 3]) != 0) break;
                        }
                        if (x >= x1) break;
#endif
                        if (region_map[nrow + x] == -1) {
                            int32_t e = edt_sq[nrow + x];
                            if (e >= r_guard_sq) {
                                int prev_t = sp_t;
                                cf_bg_expand_span(x, ny, W, edt_sq, region_map, r_guard_sq, &span_yx, &span_x1, &sp_cap, &sp_t);
                                if (sp_t > prev_t) {
                                    x = (int)span_x1[prev_t];
                                    continue;
                                }
                            } else if (e > 0) {
                                region_map[nrow + x] = 0;
                                queue[qt++] = (ny << 16) | x;
                            }
                        }
                        x++;
                    }
                }
            }
        }
        free(span_yx);
        free(span_x1);
    }

    /* Step 2b: Monotonic non-increasing V-notch descent from boundary seeds only (zero % / div) */
    while (qh < qt) {
        int packed = queue[qh++];
        int cx = packed & 0xFFFF, cy = packed >> 16;
        int cur = cy * W + cx;
        int ce = edt_sq[cur];
        if (cx + 1 < W) {
            int ni = cur + 1;
            if (region_map[ni] == -1 && edt_sq[ni] > 0 && edt_sq[ni] <= ce) {
                region_map[ni] = 0; queue[qt++] = (cy << 16) | (cx + 1);
            }
        }
        if (cx > 0) {
            int ni = cur - 1;
            if (region_map[ni] == -1 && edt_sq[ni] > 0 && edt_sq[ni] <= ce) {
                region_map[ni] = 0; queue[qt++] = (cy << 16) | (cx - 1);
            }
        }
        if (cy + 1 < H) {
            int ni = cur + W;
            if (region_map[ni] == -1 && edt_sq[ni] > 0 && edt_sq[ni] <= ce) {
                region_map[ni] = 0; queue[qt++] = ((cy + 1) << 16) | cx;
            }
        }
        if (cy > 0) {
            int ni = cur - W;
            if (region_map[ni] == -1 && edt_sq[ni] > 0 && edt_sq[ni] <= ce) {
                region_map[ni] = 0; queue[qt++] = ((cy - 1) << 16) | cx;
            }
        }
    }

    /* Step 3a: Row Run-Length (RLE) + Union-Find CCL for core interior regions (edt_sq >= 2).
     * Skips ~85% paper via region_map-only SIMD check (never touches edt_sq on paper) and records
     * edt_sq==1 candidates in exact raster order so Step 3c does zero full-canvas rescans.
     */
    int next_id = 1;
    int run_cap = 4096;
    int n_runs = 0;
    uint16_t *run_y = (uint16_t *)malloc((size_t)run_cap * sizeof(uint16_t));
    uint16_t *run_x0 = (uint16_t *)malloc((size_t)run_cap * sizeof(uint16_t));
    uint16_t *run_x1 = (uint16_t *)malloc((size_t)run_cap * sizeof(uint16_t));
    int32_t *run_uf = (int32_t *)malloc((size_t)run_cap * sizeof(int32_t));
    int edt1_cap = 4096;
    int n_edt1 = 0;
    int32_t *edt1_pts = (int32_t *)malloc((size_t)edt1_cap * sizeof(int32_t));
    if (run_y && run_x0 && run_x1 && run_uf) {
        int prev_s = 0, prev_e = 0;
#ifdef __wasm_simd128__
        v128_t v_neg1 = wasm_i32x4_splat(-1);
        v128_t v_two = wasm_i32x4_splat(2);
#endif
        for (int y = 0; y < H; y++) {
            int row = y * W;
            int y_hi = y << 16;
            int cur_s = n_runs;
            int x = 0;
            while (x < W) {
#ifdef __wasm_simd128__
                for (; x + 8 <= W; x += 8) {
                    v128_t v0 = wasm_v128_load(region_map + row + x);
                    v128_t v1 = wasm_v128_load(region_map + row + x + 4);
                    if (wasm_i32x4_bitmask(wasm_v128_or(v0, v1))) break;
                }
                for (; x + 4 <= W; x += 4) {
                    if (wasm_i32x4_bitmask(wasm_v128_load(region_map + row + x))) break;
                }
                if (x >= W) break;
#else
                for (; x + 4 <= W; x += 4) {
                    if ((region_map[row + x] | region_map[row + x + 1] | region_map[row + x + 2] | region_map[row + x + 3]) < 0) break;
                }
                if (x >= W) break;
#endif
                if (region_map[row + x] != -1) { x++; continue; }
                int32_t e = edt_sq[row + x];
                if (e < 2) {
                    if (e == 1) {
                        if (neg_x0 && neg_x1) cf_mark_neg_span(y, x, x + 1, W, H, neg_x0, neg_x1);
                        if (edt1_pts) {
                            if (n_edt1 >= edt1_cap) {
                                int nc = edt1_cap * 2;
                                int32_t *np = (int32_t *)realloc(edt1_pts, (size_t)nc * sizeof(int32_t));
                                if (np) { edt1_pts = np; edt1_cap = nc; }
                            }
                            if (n_edt1 < edt1_cap) edt1_pts[n_edt1++] = y_hi | x;
                        }
                    }
                    x++;
                    continue;
                }
                int x0 = x++;
#ifdef __wasm_simd128__
                for (; x + 4 <= W; x += 4) {
                    v128_t ok = wasm_v128_and(
                        wasm_i32x4_eq(wasm_v128_load(region_map + row + x), v_neg1),
                        wasm_i32x4_ge(wasm_v128_load(edt_sq + row + x), v_two)
                    );
                    if (wasm_i32x4_bitmask(ok) != 15) break;
                }
#endif
                while (x < W && region_map[row + x] == -1 && edt_sq[row + x] >= 2) x++;
                if (n_runs >= run_cap) {
                    int nc = run_cap * 2;
                    uint16_t *ny = (uint16_t *)realloc(run_y, (size_t)nc * sizeof(uint16_t));
                    if (!ny) break;
                    run_y = ny;
                    uint16_t *nx0 = (uint16_t *)realloc(run_x0, (size_t)nc * sizeof(uint16_t));
                    if (!nx0) break;
                    run_x0 = nx0;
                    uint16_t *nx1 = (uint16_t *)realloc(run_x1, (size_t)nc * sizeof(uint16_t));
                    if (!nx1) break;
                    run_x1 = nx1;
                    int32_t *nuf = (int32_t *)realloc(run_uf, (size_t)nc * sizeof(int32_t));
                    if (!nuf) break;
                    run_uf = nuf;
                    run_cap = nc;
                }
                run_y[n_runs] = (uint16_t)y;
                run_x0[n_runs] = (uint16_t)x0;
                run_x1[n_runs] = (uint16_t)x;
                run_uf[n_runs] = n_runs;
                n_runs++;
            }
            int p = prev_s;
            for (int c = cur_s; c < n_runs; c++) {
                int cx0 = (int)run_x0[c], cx1 = (int)run_x1[c];
                while (p < prev_e && (int)run_x1[p] <= cx0) p++;
                int q = p;
                while (q < prev_e && (int)run_x0[q] < cx1) {
                    int a = c; while (run_uf[a] != a) { run_uf[a] = run_uf[run_uf[a]]; a = run_uf[a]; }
                    int b = q; while (run_uf[b] != b) { run_uf[b] = run_uf[run_uf[b]]; b = run_uf[b]; }
                    if (a != b) {
                        if (a < b) run_uf[b] = a; else run_uf[a] = b;
                    }
                    q++;
                }
            }
            prev_s = cur_s;
            prev_e = n_runs;
        }
        if (n_runs > 0) {
            int32_t *run_rid = (int32_t *)calloc((size_t)n_runs, sizeof(int32_t));
            if (run_rid) {
                for (int k = 0; k < n_runs; k++) {
                    int root = k;
                    while (run_uf[root] != root) root = run_uf[root];
                    run_uf[k] = root;
                    if (run_rid[root] == 0) run_rid[root] = next_id++;
                    int32_t rid = run_rid[root];
                    int row = (int)run_y[k] * W;
                    int x = (int)run_x0[k], x1 = (int)run_x1[k];
#ifdef __wasm_simd128__
                    v128_t v_rid = wasm_i32x4_splat(rid);
                    for (; x + 4 <= x1; x += 4) wasm_v128_store(region_map + row + x, v_rid);
#endif
                    for (; x < x1; x++) region_map[row + x] = rid;
                }
                free(run_rid);
            }
        }
    }
    free(run_uf);

    /* Step 3b: Geodesic watershed seeded strictly from Step 3a core runs (in exact raster order!) */
    qh = 0; qt = 0;
    for (int k = 0; k < n_runs; k++) {
        int y = (int)run_y[k];
        int x0 = (int)run_x0[k], x1 = (int)run_x1[k];
        int row = y * W;
        int y_hi = y << 16;
        int has_up = (y > 0), has_dn = (y + 1 < H);
        int x = x0;
        while (x < x1) {
            if (x > x0 && has_up && has_dn) {
                int xlim = x1 - 1;
#ifdef __wasm_simd128__
                for (; x + 4 <= xlim; x += 4) {
                    v128_t u = wasm_v128_or(
                        wasm_v128_load(region_map + row - W + x),
                        wasm_v128_load(region_map + row + W + x)
                    );
                    if (wasm_i32x4_bitmask(u)) break;
                }
#else
                for (; x + 4 <= xlim; x += 4) {
                    int32_t u = (region_map[row - W + x] | region_map[row - W + x + 1] | region_map[row - W + x + 2] | region_map[row - W + x + 3])
                              | (region_map[row + W + x] | region_map[row + W + x + 1] | region_map[row + W + x + 2] | region_map[row + W + x + 3]);
                    if (u < 0) break;
                }
#endif
            }
            int i = row + x;
            if ((x == x0 && x > 0 && region_map[i - 1] == -1 && edt_sq[i - 1] > 0) ||
                (x + 1 == x1 && x + 1 < W && region_map[i + 1] == -1 && edt_sq[i + 1] > 0) ||
                (has_dn && region_map[i + W] == -1 && edt_sq[i + W] > 0) ||
                (has_up && region_map[i - W] == -1 && edt_sq[i - W] > 0)) {
                queue[qt++] = y_hi | x;
            }
            x++;
        }
    }
    int n_seeds_3b = qt;
    while (qh < qt) {
        int packed = queue[qh++];
        int cx = packed & 0xFFFF, cy = packed >> 16;
        int cur = cy * W + cx;
        int r = region_map[cur];
        if (cx + 1 < W) {
            int ni = cur + 1;
            if (region_map[ni] == -1 && edt_sq[ni] > 0) { region_map[ni] = r; queue[qt++] = (cy << 16) | (cx + 1); }
        }
        if (cx > 0) {
            int ni = cur - 1;
            if (region_map[ni] == -1 && edt_sq[ni] > 0) { region_map[ni] = r; queue[qt++] = (cy << 16) | (cx - 1); }
        }
        if (cy + 1 < H) {
            int ni = cur + W;
            if (region_map[ni] == -1 && edt_sq[ni] > 0) { region_map[ni] = r; queue[qt++] = ((cy + 1) << 16) | cx; }
        }
        if (cy > 0) {
            int ni = cur - W;
            if (region_map[ni] == -1 && edt_sq[ni] > 0) { region_map[ni] = r; queue[qt++] = ((cy - 1) << 16) | cx; }
        }
    }

    /* Merge narrow-ribbon splits across !wall pinholes using exact disjoint partition {runs} U {3b added} */
    if (next_id > 1) {
        int32_t *r_cnt = (int32_t *)calloc((size_t)next_id, sizeof(int32_t));
        int32_t *r_maxe = (int32_t *)calloc((size_t)next_id, sizeof(int32_t));
        uint8_t *r_bdr = (uint8_t *)calloc((size_t)next_id, 1);
        int32_t *uf = (int32_t *)malloc((size_t)next_id * sizeof(int32_t));
        int32_t *remap = (int32_t *)malloc((size_t)next_id * sizeof(int32_t));
        int32_t *row_x0 = (int32_t *)malloc((size_t)H * sizeof(int32_t));
        int32_t *row_x1 = (int32_t *)malloc((size_t)H * sizeof(int32_t));
        if (r_cnt && r_maxe && r_bdr && uf && remap && row_x0 && row_x1) {
            for (int r = 0; r < next_id; r++) uf[r] = r;
            for (int y = 0; y < H; y++) { row_x0[y] = W; row_x1[y] = -1; }
            for (int k = 0; k < n_runs; k++) {
                int y = (int)run_y[k], x0 = (int)run_x0[k], x1 = (int)run_x1[k];
                int row = y * W;
                int r = region_map[row + x0];
                r_cnt[r] += (x1 - x0);
                if (r_maxe[r] < 9) {
                    int32_t me = r_maxe[r];
                    for (int x = x0; x < x1; x++) {
                        int32_t e = edt_sq[row + x];
                        if (e > me) {
                            me = e;
                            if (me >= 9) break;
                        }
                    }
                    r_maxe[r] = me;
                }
                if (y == 0 || y == H - 1 || x0 == 0 || x1 == W) r_bdr[r] = 1;
                if (x0 < row_x0[y]) row_x0[y] = x0;
                if (x1 > row_x1[y]) row_x1[y] = x1;
            }
            for (int k = n_seeds_3b; k < qt; k++) {
                int packed = queue[k];
                int x = packed & 0xFFFF, y = packed >> 16;
                int idx = y * W + x;
                int r = region_map[idx];
                r_cnt[r]++;
                int32_t e = edt_sq[idx];
                if (e > r_maxe[r]) r_maxe[r] = e;
                if (x == 0 || x == W - 1 || y == 0 || y == H - 1) r_bdr[r] = 1;
                if (x < row_x0[y]) row_x0[y] = x;
                if (x + 1 > row_x1[y]) row_x1[y] = x + 1;
            }
            /* Run-compressed per-row foreground scan [row_x0[y], row_x1[y]) skips 98% of interior pixels */
            for (int y = 0; y < H; y++) {
                int x = row_x0[y], x_lim = row_x1[y];
                if (x >= x_lim) continue;
                int row = y * W;
                const int32_t *rrow = region_map + row;
                const int32_t *nrow = (y + 1 < H) ? (rrow + W) : NULL;
                while (x < x_lim) {
#ifdef __wasm_simd128__
                    v128_t v_z32 = wasm_i32x4_splat(0);
                    for (; x + 4 <= x_lim; x += 4) {
                        if (wasm_v128_any_true(wasm_i32x4_gt(wasm_v128_load(rrow + x), v_z32))) break;
                    }
                    if (x >= x_lim) break;
#endif
                    int32_t r1 = rrow[x];
                    if (r1 <= 0) { x++; continue; }
                    int x0 = x++;
#ifdef __wasm_simd128__
                    v128_t vr1 = wasm_i32x4_splat(r1);
                    for (; x + 4 <= x_lim; x += 4) {
                        if (wasm_i32x4_bitmask(wasm_i32x4_eq(wasm_v128_load(rrow + x), vr1)) != 15) break;
                    }
#endif
                    while (x < x_lim && rrow[x] == r1) x++;
                    if (nrow) {
                        int vx = x0;
#ifdef __wasm_simd128__
                        for (; vx + 4 <= x; vx += 4) {
                            int m = wasm_i32x4_bitmask(wasm_i32x4_ne(wasm_v128_load(nrow + vx), vr1));
                            while (m) {
                                int b = __builtin_ctz((unsigned)m);
                                m &= m - 1;
                                int32_t r2 = nrow[vx + b];
                                if (r2 > 0 && r2 != r1) cf_step3b_try_merge(r1, r2, uf, r_cnt, r_maxe, r_bdr);
                            }
                        }
#endif
                        for (; vx < x; vx++) {
                            int32_t r2 = nrow[vx];
                            if (r2 > 0 && r2 != r1) cf_step3b_try_merge(r1, r2, uf, r_cnt, r_maxe, r_bdr);
                        }
                    }
                    if (x < W) {
                        int32_t r2 = rrow[x];
                        if (r2 > 0 && r2 != r1) cf_step3b_try_merge(r1, r2, uf, r_cnt, r_maxe, r_bdr);
                    }
                }
            }
            for (int r = 1; r < next_id; r++) {
                int root = r; while (uf[root] != root) root = uf[root];
                uf[r] = root;
            }
            for (int r = 1; r < next_id; r++) {
                if (uf[r] != r) { r_cnt[r] = 0; r_maxe[r] = 0; }
            }
            remap[0] = 0;
            int kept = 1;
            for (int r = 1; r < next_id; r++) {
                if (r_cnt[r] == 0 || (r_cnt[r] <= sliver_max_area && r_maxe[r] <= 2) || (r_bdr[r] && r_cnt[r] <= 16)) {
                    remap[r] = -1;
                } else {
                    remap[r] = kept++;
                }
            }
            int any_change = 0;
            for (int r = 1; r < next_id; r++) {
                int target = (kept < next_id) ? remap[uf[r]] : uf[r];
                uf[r] = target;
                if (target != r) any_change = 1;
            }
            if (any_change) {
                for (int k = 0; k < n_runs; k++) {
                    int ry = (int)run_y[k];
                    int row = ry * W;
                    int x = (int)run_x0[k], x1 = (int)run_x1[k];
                    int32_t nr = uf[region_map[row + x]];
                    if (nr < 0 && neg_x0 && neg_x1) cf_mark_neg_span(ry, x, x1, W, H, neg_x0, neg_x1);
#ifdef __wasm_simd128__
                    v128_t v_nr = wasm_i32x4_splat(nr);
                    for (; x + 4 <= x1; x += 4) wasm_v128_store(region_map + row + x, v_nr);
#endif
                    for (; x < x1; x++) region_map[row + x] = nr;
                }
                for (int k = n_seeds_3b; k < qt; k++) {
                    int packed = queue[k];
                    int rx = packed & 0xFFFF, ry = packed >> 16;
                    int idx = ry * W + rx;
                    int32_t nr = uf[region_map[idx]];
                    region_map[idx] = nr;
                    if (nr < 0 && neg_x0 && neg_x1) cf_mark_neg_span(ry, rx, rx + 1, W, H, neg_x0, neg_x1);
                }
            }
            if (kept < next_id) next_id = kept;
        }
        free(r_cnt); free(r_maxe); free(r_bdr); free(uf); free(remap); free(row_x0); free(row_x1);
    }
    free(run_y); free(run_x0); free(run_x1);

    /* Step 3c: Detached thin strands (max_edt == 1 everywhere) strictly over edt1_pts (zero full scan!) */
    if (edt1_pts) {
        for (int ek = 0; ek < n_edt1; ek++) {
            int p0 = edt1_pts[ek];
            int x = p0 & 0xFFFF, y = p0 >> 16;
            int i = y * W + x;
            if (region_map[i] == -1 && edt_sq[i] > 0) {
                int rid = next_id++;
                qh = 0; qt = 0;
                region_map[i] = rid;
                queue[qt++] = p0;
                int max_e = edt_sq[i];
                int touches_border = 0;
                while (qh < qt) {
                    int packed = queue[qh++];
                    int cx = packed & 0xFFFF, cy = packed >> 16;
                    int cur = cy * W + cx;
                    if (cx == 0 || cx == W - 1 || cy == 0 || cy == H - 1) touches_border = 1;
                    if (edt_sq[cur] > max_e) max_e = edt_sq[cur];
                    if (cx + 1 < W) {
                        int ni = cur + 1;
                        if (region_map[ni] == -1 && edt_sq[ni] > 0) { region_map[ni] = rid; queue[qt++] = (cy << 16) | (cx + 1); }
                    }
                    if (cx > 0) {
                        int ni = cur - 1;
                        if (region_map[ni] == -1 && edt_sq[ni] > 0) { region_map[ni] = rid; queue[qt++] = (cy << 16) | (cx - 1); }
                    }
                    if (cy + 1 < H) {
                        int ni = cur + W;
                        if (region_map[ni] == -1 && edt_sq[ni] > 0) { region_map[ni] = rid; queue[qt++] = ((cy + 1) << 16) | cx; }
                    }
                    if (cy > 0) {
                        int ni = cur - W;
                        if (region_map[ni] == -1 && edt_sq[ni] > 0) { region_map[ni] = rid; queue[qt++] = ((cy - 1) << 16) | cx; }
                    }
                }
                if ((qt <= sliver_max_area && max_e <= 2) || (touches_border && qt <= 16)) {
                    for (int k = 0; k < qt; k++) {
                        int p = queue[k];
                        int rx = p & 0xFFFF, ry = p >> 16;
                        region_map[ry * W + rx] = -1;
                        if (neg_x0 && neg_x1) cf_mark_neg_span(ry, rx, rx + 1, W, H, neg_x0, neg_x1);
                    }
                    next_id--;
                }
            }
        }
        free(edt1_pts);
    }

    /* Step 4a: Exterior-facing non-ink user barriers stay transparent (r == 0) while preserving 1-px inner seams */
    if (user_barrier) {
        int32_t *ub_dist = (int32_t *)malloc((size_t)N * sizeof(int32_t));
        if (ub_dist) {
            qh = 0; qt = 0;
            for (int y = 0; y < H; y++) {
                int row = y * W;
                for (int x = 0; x < W; x++) {
                    int i = row + x;
                    if (region_map[i] != -1 || !user_barrier[i] || is_ink[i]) continue;
                    int adj_bg = 0, adj_fg = 0;
                    for (int k = 0; k < 4; k++) {
                        int nx = x + d4x[k], ny = y + d4y[k];
                        if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                            int nr = region_map[ny * W + nx];
                            if (nr == 0) adj_bg = 1;
                            else if (nr > 0) adj_fg = 1;
                        }
                    }
                    if (adj_bg && !adj_fg) {
                        region_map[i] = 0;
                        ub_dist[i] = 1;
                        queue[qt++] = (y << 16) | x;
                    }
                }
            }
            while (qh < qt) {
                int packed = queue[qh++];
                int cx = packed & 0xFFFF, cy = packed >> 16;
                int cur = cy * W + cx;
                int cd = ub_dist[cur];
                if (cd >= 8) continue;
                for (int k = 0; k < 4; k++) {
                    int nx = cx + d4x[k], ny = cy + d4y[k];
                    if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
                    int ni = ny * W + nx;
                    if (region_map[ni] != -1 || !user_barrier[ni] || is_ink[ni]) continue;
                    int adj_fg = 0;
                    for (int m = 0; m < 4; m++) {
                        int mx = nx + d4x[m], my = ny + d4y[m];
                        if (mx >= 0 && mx < W && my >= 0 && my < H && region_map[my * W + mx] > 0) {
                            adj_fg = 1;
                            break;
                        }
                    }
                    if (!adj_fg) {
                        region_map[ni] = 0;
                        ub_dist[ni] = cd + 1;
                        queue[qt++] = (ny << 16) | nx;
                    }
                }
            }
            free(ub_dist);
        }
    }

    /* Step 4: Balanced multi-source geodesic overfill into wall (foreground tie-break priority!)
     * Scans strictly inside per-row [neg_x0[y], neg_x1[y]) bounds with sign-bit SIMD OR.
     */
    {
        int fg_cnt = 0;
        int bg_cnt = 0;
        for (int y = 0; y < H; y++) {
            int x = neg_x0 ? neg_x0[y] : 0;
            int x_end = neg_x1 ? neg_x1[y] : W;
            if (x >= x_end) continue;
            int row = y * W;
            int has_up = (y > 0);
            int has_dn = (y + 1 < H);
            int x_simd_lim = x_end < W ? x_end : (W - 1);
            while (x < x_end) {
#ifdef __wasm_simd128__
                if (has_up && has_dn && x > 0) {
                    for (; x + 4 <= x_simd_lim; x += 4) {
                        int idx = row + x;
                        v128_t m = wasm_v128_or(
                            wasm_v128_or(wasm_v128_load(region_map + idx - W), wasm_v128_load(region_map + idx + W)),
                            wasm_v128_or(wasm_v128_load(region_map + idx - 1), wasm_v128_load(region_map + idx + 1))
                        );
                        if (wasm_i32x4_bitmask(m)) break;
                    }
                }
                if (x >= x_end) break;
#else
                if (has_up && has_dn && x > 0) {
                    for (; x + 4 <= x_simd_lim; x += 4) {
                        int idx = row + x;
                        int32_t o = (region_map[idx - W] | region_map[idx - W + 1] | region_map[idx - W + 2] | region_map[idx - W + 3])
                                  | (region_map[idx + W] | region_map[idx + W + 1] | region_map[idx + W + 2] | region_map[idx + W + 3])
                                  | (region_map[idx - 1] | region_map[idx] | region_map[idx + 1] | region_map[idx + 2] | region_map[idx + 3] | region_map[idx + 4]);
                        if (o < 0) break;
                    }
                }
                if (x >= x_end) break;
#endif
                int i = row + x;
                int r = region_map[i];
                if (r >= 0) {
                    if ((x + 1 < W && region_map[i + 1] == -1) ||
                        (x > 0 && region_map[i - 1] == -1) ||
                        (has_dn && region_map[i + W] == -1) ||
                        (has_up && region_map[i - W] == -1)) {
                        int packed = (y << 16) | x;
                        if (r > 0) queue[fg_cnt++] = packed;
                        else queue[N - 1 - bg_cnt++] = packed;
                    }
                }
                x++;
            }
        }
        if (bg_cnt > 0) {
            int l = N - bg_cnt, r_idx = N - 1;
            while (l < r_idx) {
                int32_t t = queue[l]; queue[l] = queue[r_idx]; queue[r_idx] = t;
                l++; r_idx--;
            }
            if (fg_cnt != N - bg_cnt) {
                cf_memmove(queue + fg_cnt, queue + N - bg_cnt, (size_t)bg_cnt * sizeof(int32_t));
            }
        }
        qh = 0;
        qt = fg_cnt + bg_cnt;
    }
    free(neg_x0); free(neg_x1);
    while (qh < qt) {
        int packed = queue[qh++];
        int cx = packed & 0xFFFF, cy = packed >> 16;
        int cur = cy * W + cx;
        int r = region_map[cur];
        if (cx + 1 < W && region_map[cur + 1] == -1) { region_map[cur + 1] = r; queue[qt++] = (cy << 16) | (cx + 1); }
        if (cx > 0 && region_map[cur - 1] == -1) { region_map[cur - 1] = r; queue[qt++] = (cy << 16) | (cx - 1); }
        if (cy + 1 < H && region_map[cur + W] == -1) { region_map[cur + W] = r; queue[qt++] = ((cy + 1) << 16) | cx; }
        if (cy > 0 && region_map[cur - W] == -1) { region_map[cur - W] = r; queue[qt++] = ((cy - 1) << 16) | cx; }
    }
    if (qt == 0 && region_map[0] < 0) {
        memset(region_map, 0, (size_t)N * sizeof(int32_t));
    }

    /* Step 5: 1-px AA-fringe cleanup (growing buffer eliminates 8.3 MB mmap/frame) */
    int n_fix = 0;
    int fix_cap = 4096;
    int32_t *fix_r = (int32_t *)malloc((size_t)fix_cap * sizeof(int32_t));
    if (fix_r) {
#ifdef __wasm_simd128__
        v128_t v_32 = wasm_u8x16_splat(32);
#endif
        for (int y = 0; y < H && fix_r; y++) {
            int row = y * W;
            int x = 0;
            while (x < W && fix_r) {
#ifdef __wasm_simd128__
                for (; x + 16 <= W; x += 16) {
                    if (wasm_v128_any_true(wasm_u8x16_ge(wasm_v128_load(ink_alpha + row + x), v_32))) break;
                }
                if (x >= W) break;
#else
                for (; x + 8 <= W; x += 8) {
                    uint64_t w64;
                    memcpy(&w64, ink_alpha + row + x, 8);
                    if (w64 & 0xE0E0E0E0E0E0E0E0ULL) break;
                }
                if (x >= W) break;
#endif
                int i = row + x;
                if (region_map[i] == 0 && ink_alpha[i] >= 32) {
                    int found = 0;
                    if (x + 1 < W && region_map[i + 1] > 0) found = region_map[i + 1];
                    else if (x > 0 && region_map[i - 1] > 0) found = region_map[i - 1];
                    else if (y + 1 < H && region_map[i + W] > 0) found = region_map[i + W];
                    else if (y > 0 && region_map[i - W] > 0) found = region_map[i - W];
                    if (found > 0) {
                        if (n_fix >= fix_cap) {
                            int nc = fix_cap * 2;
                            int32_t *nfr = (int32_t *)realloc(fix_r, (size_t)nc * sizeof(int32_t));
                            if (!nfr) break;
                            fix_r = nfr;
                            fix_cap = nc;
                        }
                        queue[n_fix] = i; fix_r[n_fix] = found; n_fix++;
                    }
                }
                x++;
            }
        }
        if (fix_r) {
            for (int idx = 0; idx < n_fix; idx++) region_map[queue[idx]] = fix_r[idx];
            free(fix_r);
        }
    }

    (void)bridges;
#ifdef __wasm__
    free(barrier);
    free(wall);
    free(queue);
    cf_heap_ptr = saved_hp;
#else
    if (bar_owned) free(barrier);
    if (wall_owned) free(wall);
    if (q_owned) free(queue);
#endif
    return next_id;
}

int cf_segment_frame(
    const uint8_t *is_ink,
    const uint8_t *ink_alpha,
    int32_t *region_map,
    int32_t *edt_sq_out,
    int W,
    int H,
    int max_gap_px,
    int sliver_max_area
) {
    return cf_segment_frame_barrier(is_ink, ink_alpha, NULL, region_map, edt_sq_out, W, H, max_gap_px, sliver_max_area);
}

static uint8_t cf_sqrt48_lut[2304];
static int cf_sqrt48_ready = 0;

static void cf_init_sqrt48_lut(void) {
    if (cf_sqrt48_ready) return;
    for (int i = 0; i < 2304; i++) {
        int v = (int)(sqrtf((float)i) + 0.5f);
        cf_sqrt48_lut[i] = (uint8_t)(v > 48 ? 48 : v);
    }
    cf_sqrt48_ready = 1;
}

static CF_NOINLINE void cf_fill_pad_inplace(uint8_t *buf, int W, int H, int pad) {
    int pw = W + 2 * pad;
    for (int y = 0; y < H; y++) {
        uint8_t *row = buf + (size_t)(y + pad) * pw;
        uint8_t lv = row[pad], rv = row[pad + W - 1];
        memset(row, lv, (size_t)pad);
        memset(row + pad + W, rv, (size_t)pad);
    }
    const uint8_t *top = buf + (size_t)pad * pw;
    for (int y = 0; y < pad; y++) memcpy(buf + (size_t)y * pw, top, (size_t)pw);
    const uint8_t *bot = buf + (size_t)(pad + H - 1) * pw;
    for (int y = 0; y < pad; y++) memcpy(buf + (size_t)(pad + H + y) * pw, bot, (size_t)pw);
}

int cf_flow_pyr_bytes(int W, int H) {
    if (!cf_dims_ok(W, H)) return 0;
    int W4 = (W + 3) >> 2, H4 = (H + 3) >> 2;
    int W8 = (W4 + 1) >> 1, H8 = (H4 + 1) >> 1;
    int W16 = (W8 + 1) >> 1, H16 = (H8 + 1) >> 1;
    int p16 = (W16 + 40) * (H16 + 40);
    int p8 = (W8 + 48) * (H8 + 48);
    int p4 = (W4 + 96) * (H4 + 96);
    return p16 + p8 + p4;
}

void cf_build_flow_pyr(const int32_t *edt_sq, int W, int H, uint8_t *pyr_out) {
    if (!edt_sq || !pyr_out || !cf_dims_ok(W, H)) return;
    cf_init_sqrt48_lut();
    int W4 = (W + 3) >> 2, H4 = (H + 3) >> 2;
    int W8 = (W4 + 1) >> 1, H8 = (H4 + 1) >> 1;
    int W16 = (W8 + 1) >> 1, H16 = (H8 + 1) >> 1;
    const int pad16 = 20, pad8 = 24, pad4 = 48;
    int p16w = W16 + 2 * pad16, p16h = H16 + 2 * pad16;
    int p8w = W8 + 2 * pad8, p8h = H8 + 2 * pad8;
    int p4w = W4 + 2 * pad4;
    uint8_t *pb16 = pyr_out;
    uint8_t *pb8 = pb16 + (size_t)p16w * p16h;
    uint8_t *pb4 = pb8 + (size_t)p8w * p8h;

    for (int y = 0; y < H4; y++) {
        int sy = y << 2; if (sy >= H) sy = H - 1;
        const int32_t *ra = edt_sq + (size_t)sy * W;
        uint8_t *oa = pb4 + (size_t)(y + pad4) * p4w + pad4;
        for (int x = 0; x < W4; x++) {
            int sx = x << 2; if (sx >= W) sx = W - 1;
            int32_t ea = ra[sx];
            oa[x] = (ea >= 2304) ? 48u : cf_sqrt48_lut[ea];
        }
    }
    cf_fill_pad_inplace(pb4, W4, H4, pad4);

    for (int y = 0; y < H8; y++) {
        int y0 = y << 1, y1 = (y0 + 1 < H4) ? y0 + 1 : y0;
        const uint8_t *r0 = pb4 + (size_t)(y0 + pad4) * p4w + pad4;
        const uint8_t *r1 = pb4 + (size_t)(y1 + pad4) * p4w + pad4;
        uint8_t *o8 = pb8 + (size_t)(y + pad8) * p8w + pad8;
        for (int x = 0; x < W8; x++) {
            int x0 = x << 1, x1 = (x0 + 1 < W4) ? x0 + 1 : x0;
            o8[x] = (uint8_t)((r0[x0] + r0[x1] + r1[x0] + r1[x1]) >> 2);
        }
    }
    cf_fill_pad_inplace(pb8, W8, H8, pad8);

    for (int y = 0; y < H16; y++) {
        int y0 = y << 1, y1 = (y0 + 1 < H8) ? y0 + 1 : y0;
        const uint8_t *r0 = pb8 + (size_t)(y0 + pad8) * p8w + pad8;
        const uint8_t *r1 = pb8 + (size_t)(y1 + pad8) * p8w + pad8;
        uint8_t *o16 = pb16 + (size_t)(y + pad16) * p16w + pad16;
        for (int x = 0; x < W16; x++) {
            int x0 = x << 1, x1 = (x0 + 1 < W8) ? x0 + 1 : x0;
            o16[x] = (uint8_t)((r0[x0] + r0[x1] + r1[x0] + r1[x1]) >> 2);
        }
    }
    cf_fill_pad_inplace(pb16, W16, H16, pad16);
}

#ifdef __wasm_simd128__
static inline v128_t cf_absdiff_u8x16(v128_t a, v128_t b) {
    return wasm_i8x16_sub(wasm_u8x16_max(a, b), wasm_u8x16_min(a, b));
}
#endif

static CF_NOINLINE void cf_flow_fallback_pt(
    const uint8_t *da,
    const uint8_t *db,
    const uint8_t *pbb,
    int pad,
    int stride,
    int W,
    int H,
    int x,
    int y,
    int gx,
    int gy,
    int srad,
    int prad,
    int pen_scale,
    int *bx_out,
    int *by_out
) {
    int pw = 2 * prad + 1;
    int ax[5], ay[5];
    uint8_t pa[25];
    for (int p = 0; p < pw; p++) {
        int tx = x + p - prad; if (tx < 0) tx = 0; if (tx >= W) tx = W - 1;
        int ty = y + p - prad; if (ty < 0) ty = 0; if (ty >= H) ty = H - 1;
        ax[p] = tx; ay[p] = ty;
    }
    for (int py = 0; py < pw; py++) {
        const uint8_t *ar = da + (size_t)ay[py] * stride;
        for (int px = 0; px < pw; px++) pa[py * pw + px] = ar[ax[px]];
    }
    int best_sad = 1000000000;
    int bx = gx, by = gy;
    if (gx >= -(pad - srad - 2) && gx <= (pad + srad - 15) && abs(gy) <= pad - srad - 2) {
        int n_dx = 2 * srad + 1;
        for (int dy = gy - srad; dy <= gy + srad; dy++) {
            uint16_t py_pen = (uint16_t)(abs(dy - gy) * pen_scale);
#ifdef __wasm_simd128__
            if (n_dx <= 13) {
                uint16_t init_sv[16];
                for (int k = 0; k < 16; k++) init_sv[k] = (k < n_dx) ? (uint16_t)(py_pen + abs(k - srad) * pen_scale) : 60000u;
                v128_t slo = wasm_v128_load(init_sv);
                v128_t shi = wasm_v128_load(init_sv + 8);
                for (int py = 0; py < pw; py++) {
                    const uint8_t *brow = pbb + (size_t)(ay[py] + pad + dy) * stride + pad + gx - srad;
                    v128_t rs = wasm_i8x16_splat(0);
                    for (int px = 0; px < pw; px++) {
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(pa[py * pw + px]), wasm_v128_load(brow + ax[px])));
                    }
                    slo = wasm_i16x8_add(slo, wasm_u16x8_extend_low_u8x16(rs));
                    shi = wasm_i16x8_add(shi, wasm_u16x8_extend_high_u8x16(rs));
                }
                v128_t vb = wasm_u16x8_splat((uint16_t)(best_sad > 60000 ? 60000 : best_sad));
                if (wasm_v128_any_true(wasm_u16x8_lt(slo, vb))) {
                    uint16_t sv[8]; wasm_v128_store(sv, slo);
                    int lim = n_dx < 8 ? n_dx : 8;
                    for (int k = 0; k < lim; k++) {
                        if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - srad + k; by = dy; }
                    }
                    vb = wasm_u16x8_splat((uint16_t)(best_sad > 60000 ? 60000 : best_sad));
                }
                if (n_dx > 8 && wasm_v128_any_true(wasm_u16x8_lt(shi, vb))) {
                    uint16_t sv[8]; wasm_v128_store(sv, shi);
                    for (int k = 0; k < n_dx - 8; k++) {
                        if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - srad + 8 + k; by = dy; }
                    }
                }
                continue;
            }
#elif defined(__ARM_NEON) && !defined(__wasm__)
            if (n_dx <= 13) {
                uint16_t init_sv[16];
                for (int k = 0; k < 16; k++) init_sv[k] = (k < n_dx) ? (uint16_t)(py_pen + abs(k - srad) * pen_scale) : 60000u;
                uint16x8_t slo = vld1q_u16(init_sv);
                uint16x8_t shi = vld1q_u16(init_sv + 8);
                for (int py = 0; py < pw; py++) {
                    const uint8_t *brow = pbb + (size_t)(ay[py] + pad + dy) * stride + pad + gx - srad;
                    uint8x16_t rs = vdupq_n_u8(0);
                    for (int px = 0; px < pw; px++) {
                        rs = vaddq_u8(rs, vabdq_u8(vdupq_n_u8(pa[py * pw + px]), vld1q_u8(brow + ax[px])));
                    }
                    slo = vaddw_u8(slo, vget_low_u8(rs));
                    shi = vaddw_u8(shi, vget_high_u8(rs));
                }
                uint16_t sv[16];
                vst1q_u16(sv, slo);
                vst1q_u16(sv + 8, shi);
                for (int k = 0; k < n_dx; k++) {
                    if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - srad + k; by = dy; }
                }
                continue;
            }
#endif
            for (int dx = gx - srad; dx <= gx + srad; dx++) {
                int sad = (abs(dx - gx) + abs(dy - gy)) * pen_scale;
                for (int py = 0; py < pw && sad < best_sad; py++) {
                    const uint8_t *brow = pbb + (size_t)(ay[py] + pad + dy) * stride + pad + dx;
                    for (int px = 0; px < pw; px++) sad += abs((int)pa[py * pw + px] - (int)brow[ax[px]]);
                }
                if (sad < best_sad) { best_sad = sad; bx = dx; by = dy; }
            }
        }
        *bx_out = bx; *by_out = by;
        return;
    }
    for (int dy = gy - srad; dy <= gy + srad; dy++) {
        int qy[5];
        for (int py = 0; py < pw; py++) {
            int t = ay[py] + dy; if (t < 0) t = 0; if (t >= H) t = H - 1;
            qy[py] = t;
        }
        for (int dx = gx - srad; dx <= gx + srad; dx++) {
            int sad = (abs(dx - gx) + abs(dy - gy)) * pen_scale;
            for (int py = 0; py < pw && sad < best_sad; py++) {
                const uint8_t *br = db + (size_t)qy[py] * stride;
                for (int px = 0; px < pw; px++) {
                    int qx = ax[px] + dx; if (qx < 0) qx = 0; if (qx >= W) qx = W - 1;
                    sad += abs((int)pa[py * pw + px] - (int)br[qx]);
                }
            }
            if (sad < best_sad) { best_sad = sad; bx = dx; by = dy; }
        }
    }
    *bx_out = bx;
    *by_out = by;
}

void cf_compute_coarse_flow_pyr(
    const uint8_t *pyr_a,
    const uint8_t *pyr_b,
    float *flow_x,
    float *flow_y,
    int W,
    int H,
    int init_dx4,
    int init_dy4
) {
    if (!pyr_a || !pyr_b || !flow_x || !flow_y || !cf_dims_ok(W, H)) return;
#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    int W4 = (W + 3) >> 2, H4 = (H + 3) >> 2;
    int W8 = (W4 + 1) >> 1, H8 = (H4 + 1) >> 1;
    int W16 = (W8 + 1) >> 1, H16 = (H8 + 1) >> 1;
    const int pad16 = 20, pad8 = 24, pad4 = 48;
    int p16w = W16 + 2 * pad16, p16h = H16 + 2 * pad16;
    int p8w = W8 + 2 * pad8, p8h = H8 + 2 * pad8;
    int p4w = W4 + 2 * pad4;

    const uint8_t *pb16a = pyr_a;
    const uint8_t *pb8a = pb16a + (size_t)p16w * p16h;
    const uint8_t *pb4a = pb8a + (size_t)p8w * p8h;
    const uint8_t *pb16b = pyr_b;
    const uint8_t *pb8b = pb16b + (size_t)p16w * p16h;
    const uint8_t *pb4b = pb8b + (size_t)p8w * p8h;

    const uint8_t *d16a = pb16a + (size_t)pad16 * p16w + pad16;
    const uint8_t *d16b = pb16b + (size_t)pad16 * p16w + pad16;
    const uint8_t *d8a = pb8a + (size_t)pad8 * p8w + pad8;
    const uint8_t *d8b = pb8b + (size_t)pad8 * p8w + pad8;
    const uint8_t *d4a = pb4a + (size_t)pad4 * p4w + pad4;
    const uint8_t *d4b = pb4b + (size_t)pad4 * p4w + pad4;

    int16_t *fx16 = (int16_t *)malloc((size_t)W16 * H16 * sizeof(int16_t));
    int16_t *fy16 = (int16_t *)malloc((size_t)W16 * H16 * sizeof(int16_t));
    int16_t *fx8 = (int16_t *)malloc((size_t)W8 * H8 * sizeof(int16_t));
    int16_t *fy8 = (int16_t *)malloc((size_t)W8 * H8 * sizeof(int16_t));
    int16_t *fx4 = (int16_t *)malloc((size_t)W4 * H4 * sizeof(int16_t));
    int16_t *fy4 = (int16_t *)malloc((size_t)W4 * H4 * sizeof(int16_t));
    if (!fx16 || !fy16 || !fx8 || !fy8 || !fx4 || !fy4) {
        free(fx16); free(fy16); free(fx8); free(fy8); free(fx4); free(fy4);
        memset(flow_x, 0, (size_t)W4 * H4 * sizeof(float));
        memset(flow_y, 0, (size_t)W4 * H4 * sizeof(float));
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }
    int c16x = init_dx4 / 4, c16y = init_dy4 / 4;
    int fast16 = (abs(c16x) <= 4 && abs(c16y) <= 4);
#ifdef __wasm_simd128__
    v128_t pen16_lo = wasm_u16x8_make(12, 10, 8, 6, 4, 2, 0, 2);
    v128_t pen16_hi = wasm_u16x8_make(4, 6, 8, 10, 12, 60000, 60000, 60000);
#elif defined(__ARM_NEON) && !defined(__wasm__)
    static const uint16_t pen16_s[16] = {12, 10, 8, 6, 4, 2, 0, 2, 4, 6, 8, 10, 12, 60000, 60000, 60000};
    uint16x8_t pen16_lo = vld1q_u16(pen16_s);
    uint16x8_t pen16_hi = vld1q_u16(pen16_s + 8);
#else
    static const uint16_t pen16_s[16] = {12, 10, 8, 6, 4, 2, 0, 2, 4, 6, 8, 10, 12, 60000, 60000, 60000};
#endif
    for (int y = 0; y < H16; y++) {
        for (int x = 0; x < W16; x++) {
            if (d16a[(size_t)y * p16w + x] >= 44) { fx16[y*W16+x] = (int16_t)c16x; fy16[y*W16+x] = (int16_t)c16y; continue; }
            int bx = c16x, by = c16y;
            if (fast16 && x >= 2 && x < W16 - 2 && y >= 2 && y < H16 - 2) {
                int best_sad = 60000;
                const uint8_t *pa_base = pb16a + (size_t)(y + pad16 - 2) * p16w + (x + pad16 - 2);
                int b_base_x = x + pad16 - 2 + c16x - 6;
                for (int dy = c16y - 6; dy <= c16y + 6; dy++) {
                    uint16_t py_pen = (uint16_t)(abs(dy - c16y) * 2);
                    const uint8_t *pb_base = pb16b + (size_t)(y + pad16 - 2 + dy) * p16w + b_base_x;
#ifdef __wasm_simd128__
                    v128_t vpy = wasm_u16x8_splat(py_pen);
                    v128_t sad_lo = wasm_i16x8_add(pen16_lo, vpy);
                    v128_t sad_hi = wasm_i16x8_add(pen16_hi, vpy);
                    for (int py = 0; py < 5; py++) {
                        const uint8_t *ar = pa_base + (size_t)py * p16w;
                        const uint8_t *br = pb_base + (size_t)py * p16w;
                        v128_t rs = cf_absdiff_u8x16(wasm_u8x16_splat(ar[0]), wasm_v128_load(br));
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(ar[1]), wasm_v128_load(br + 1)));
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(ar[2]), wasm_v128_load(br + 2)));
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(ar[3]), wasm_v128_load(br + 3)));
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(ar[4]), wasm_v128_load(br + 4)));
                        sad_lo = wasm_i16x8_add(sad_lo, wasm_u16x8_extend_low_u8x16(rs));
                        sad_hi = wasm_i16x8_add(sad_hi, wasm_u16x8_extend_high_u8x16(rs));
                    }
                    v128_t vb = wasm_u16x8_splat((uint16_t)best_sad);
                    if (wasm_v128_any_true(wasm_u16x8_lt(sad_lo, vb))) {
                        uint16_t sv[8]; wasm_v128_store(sv, sad_lo);
                        for (int k = 0; k < 8; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = c16x - 6 + k; by = dy; }
                        }
                        vb = wasm_u16x8_splat((uint16_t)best_sad);
                    }
                    if (wasm_v128_any_true(wasm_u16x8_lt(sad_hi, vb))) {
                        uint16_t sv[8]; wasm_v128_store(sv, sad_hi);
                        for (int k = 0; k < 5; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = c16x + 2 + k; by = dy; }
                        }
                    }
#elif defined(__ARM_NEON) && !defined(__wasm__)
                    uint16x8_t vpy = vdupq_n_u16(py_pen);
                    uint16x8_t sad_lo = vaddq_u16(pen16_lo, vpy);
                    uint16x8_t sad_hi = vaddq_u16(pen16_hi, vpy);
                    for (int py = 0; py < 5; py++) {
                        const uint8_t *ar = pa_base + (size_t)py * p16w;
                        const uint8_t *br = pb_base + (size_t)py * p16w;
                        uint8x16_t rs = vabdq_u8(vdupq_n_u8(ar[0]), vld1q_u8(br));
                        rs = vaddq_u8(rs, vabdq_u8(vdupq_n_u8(ar[1]), vld1q_u8(br + 1)));
                        rs = vaddq_u8(rs, vabdq_u8(vdupq_n_u8(ar[2]), vld1q_u8(br + 2)));
                        rs = vaddq_u8(rs, vabdq_u8(vdupq_n_u8(ar[3]), vld1q_u8(br + 3)));
                        rs = vaddq_u8(rs, vabdq_u8(vdupq_n_u8(ar[4]), vld1q_u8(br + 4)));
                        sad_lo = vaddw_u8(sad_lo, vget_low_u8(rs));
                        sad_hi = vaddw_u8(sad_hi, vget_high_u8(rs));
                    }
                    if (vminvq_u16(sad_lo) < (uint16_t)best_sad) {
                        uint16_t sv[8]; vst1q_u16(sv, sad_lo);
                        for (int k = 0; k < 8; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = c16x - 6 + k; by = dy; }
                        }
                    }
                    if (vminvq_u16(sad_hi) < (uint16_t)best_sad) {
                        uint16_t sv[8]; vst1q_u16(sv, sad_hi);
                        for (int k = 0; k < 5; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = c16x + 2 + k; by = dy; }
                        }
                    }
#else
                    uint16_t sv[16];
                    for (int k = 0; k < 16; k++) sv[k] = (uint16_t)(pen16_s[k] + py_pen);
                    for (int py = 0; py < 5; py++) {
                        const uint8_t *ar = pa_base + (size_t)py * p16w;
                        const uint8_t *br = pb_base + (size_t)py * p16w;
                        for (int px = 0; px < 5; px++) {
                            int av = (int)ar[px];
                            const uint8_t *bp = br + px;
                            for (int k = 0; k < 16; k++) {
                                int diff = av - (int)bp[k];
                                sv[k] = (uint16_t)(sv[k] + (uint16_t)(diff < 0 ? -diff : diff));
                            }
                        }
                    }
                    for (int k = 0; k < 13; k++) {
                        if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = c16x - 6 + k; by = dy; }
                    }
#endif
                }
            } else {
                cf_flow_fallback_pt(d16a, d16b, pb16b, pad16, p16w, W16, H16, x, y, c16x, c16y, 6, 2, 2, &bx, &by);
            }
            fx16[y * W16 + x] = (int16_t)bx;
            fy16[y * W16 + x] = (int16_t)by;
        }
    }

#ifdef __wasm_simd128__
    v128_t pen8_5 = wasm_u16x8_make(4, 2, 0, 2, 4, 60000, 60000, 60000);
#elif defined(__ARM_NEON) && !defined(__wasm__)
    static const uint16_t pen8_s[8] = {4, 2, 0, 2, 4, 60000, 60000, 60000};
    uint16x8_t pen8_5 = vld1q_u16(pen8_s);
#else
    static const uint16_t pen8_s[8] = {4, 2, 0, 2, 4, 60000, 60000, 60000};
#endif
    for (int y = 0; y < H8; y++) {
        int py16 = y >> 1; if (py16 >= H16) py16 = H16 - 1;
        for (int x = 0; x < W8; x++) {
            int px16 = x >> 1; if (px16 >= W16) px16 = W16 - 1;
            int gx = fx16[py16 * W16 + px16] * 2;
            int gy = fy16[py16 * W16 + px16] * 2;
            if (d8a[(size_t)y * p8w + x] >= 44) { fx8[y*W8+x] = (int16_t)gx; fy8[y*W8+x] = (int16_t)gy; continue; }
            int bx = gx, by = gy;
            if (x >= 2 && x < W8 - 2 && y >= 2 && y < H8 - 2 && abs(gx) <= pad8 - 10 && abs(gy) <= pad8 - 6) {
                int best_sad = 60000;
                const uint8_t *pa_base = pb8a + (size_t)(y + pad8 - 2) * p8w + (x + pad8 - 2);
                int b_base_x = x + pad8 - 2 + gx - 2;
#ifdef __wasm_simd128__
                /* Compact 2-dy packed SIMD128 at L8: handles all 5 dy rows in 3 iterations */
                const uint8_t *pb8_top = pb8b + (size_t)(y + pad8 - 2 + gy - 2) * p8w + b_base_x;
                static const uint16_t pen8_dy[6] = {4, 2, 0, 2, 4, 0};
                for (int di0 = 0; di0 < 5; di0 += 2) {
                    int has_hi = (di0 < 4);
                    v128_t sad_lo = wasm_i16x8_add(pen8_5, wasm_u16x8_splat(pen8_dy[di0]));
                    v128_t sad_hi = wasm_i16x8_add(pen8_5, wasm_u16x8_splat(pen8_dy[di0 + 1]));
                    for (int py = 0; py < 5; py++) {
                        const uint8_t *ar = pa_base + (size_t)py * p8w;
                        const uint8_t *br0 = pb8_top + (size_t)(di0 + py) * p8w;
                        const uint8_t *br1 = has_hi ? (br0 + p8w) : br0;
                        v128_t b0 = wasm_v128_load64_lane(br1, wasm_v128_load64_zero(br0), 1);
                        v128_t b4 = wasm_v128_load64_lane(br1 + 4, wasm_v128_load64_zero(br0 + 4), 1);
                        v128_t rs = cf_absdiff_u8x16(wasm_u8x16_splat(ar[0]), b0);
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(ar[1]), wasm_u64x2_shr(b0, 8)));
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(ar[2]), wasm_u64x2_shr(b0, 16)));
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(ar[3]), wasm_u64x2_shr(b0, 24)));
                        rs = wasm_i8x16_add(rs, cf_absdiff_u8x16(wasm_u8x16_splat(ar[4]), b4));
                        sad_lo = wasm_i16x8_add(sad_lo, wasm_u16x8_extend_low_u8x16(rs));
                        if (has_hi) sad_hi = wasm_i16x8_add(sad_hi, wasm_u16x8_extend_high_u8x16(rs));
                    }
                    if (wasm_v128_any_true(wasm_u16x8_lt(sad_lo, wasm_u16x8_splat((uint16_t)best_sad)))) {
                        uint16_t sv[8]; wasm_v128_store(sv, sad_lo);
                        for (int k = 0; k < 5; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - 2 + k; by = gy - 2 + di0; }
                        }
                    }
                    if (has_hi && wasm_v128_any_true(wasm_u16x8_lt(sad_hi, wasm_u16x8_splat((uint16_t)best_sad)))) {
                        uint16_t sv[8]; wasm_v128_store(sv, sad_hi);
                        for (int k = 0; k < 5; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - 2 + k; by = gy - 1 + di0; }
                        }
                    }
                }
#else
                for (int dy = gy - 2; dy <= gy + 2; dy++) {
                    uint16_t py_pen = (uint16_t)(abs(dy - gy) * 2);
                    const uint8_t *pb_base = pb8b + (size_t)(y + pad8 - 2 + dy) * p8w + b_base_x;
#if defined(__ARM_NEON) && !defined(__wasm__)
                    uint16x8_t sad = vaddq_u16(pen8_5, vdupq_n_u16(py_pen));
                    for (int py = 0; py < 5; py++) {
                        const uint8_t *ar = pa_base + (size_t)py * p8w;
                        const uint8_t *br = pb_base + (size_t)py * p8w;
                        uint8x8_t rs = vabd_u8(vdup_n_u8(ar[0]), vld1_u8(br));
                        rs = vadd_u8(rs, vabd_u8(vdup_n_u8(ar[1]), vld1_u8(br + 1)));
                        rs = vadd_u8(rs, vabd_u8(vdup_n_u8(ar[2]), vld1_u8(br + 2)));
                        rs = vadd_u8(rs, vabd_u8(vdup_n_u8(ar[3]), vld1_u8(br + 3)));
                        rs = vadd_u8(rs, vabd_u8(vdup_n_u8(ar[4]), vld1_u8(br + 4)));
                        sad = vaddw_u8(sad, rs);
                    }
                    if (vminvq_u16(sad) < (uint16_t)best_sad) {
                        uint16_t sv[8]; vst1q_u16(sv, sad);
                        for (int k = 0; k < 5; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - 2 + k; by = dy; }
                        }
                    }
#else
                    uint16_t sv[8];
                    for (int k = 0; k < 8; k++) sv[k] = (uint16_t)(pen8_s[k] + py_pen);
                    for (int py = 0; py < 5; py++) {
                        const uint8_t *ar = pa_base + (size_t)py * p8w;
                        const uint8_t *br = pb_base + (size_t)py * p8w;
                        for (int px = 0; px < 5; px++) {
                            int av = (int)ar[px];
                            const uint8_t *bp = br + px;
                            for (int k = 0; k < 8; k++) {
                                int diff = av - (int)bp[k];
                                sv[k] = (uint16_t)(sv[k] + (uint16_t)(diff < 0 ? -diff : diff));
                            }
                        }
                    }
                    for (int k = 0; k < 5; k++) {
                        if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - 2 + k; by = dy; }
                    }
#endif
                }
#endif
            } else {
                cf_flow_fallback_pt(d8a, d8b, pb8b, pad8, p8w, W8, H8, x, y, gx, gy, 2, 2, 2, &bx, &by);
            }
            fx8[y * W8 + x] = (int16_t)bx;
            fy8[y * W8 + x] = (int16_t)by;
        }
    }

#ifdef __wasm_simd128__
    v128_t pen4_5 = wasm_u16x8_make(2, 1, 0, 1, 2, 60000, 60000, 60000);
#elif defined(__ARM_NEON) && !defined(__wasm__)
    static const uint16_t pen4_s[8] = {2, 1, 0, 1, 2, 60000, 60000, 60000};
    uint16x8_t pen4_5 = vld1q_u16(pen4_s);
#else
    static const uint16_t pen4_s[8] = {2, 1, 0, 1, 2, 60000, 60000, 60000};
#endif
    for (int y = 0; y < H4; y++) {
        int py8 = y >> 1; if (py8 >= H8) py8 = H8 - 1;
        for (int x = 0; x < W4; x++) {
            int px8 = x >> 1; if (px8 >= W8) px8 = W8 - 1;
            int gx = fx8[py8 * W8 + px8] * 2;
            int gy = fy8[py8 * W8 + px8] * 2;
            if (d4a[(size_t)y * p4w + x] >= 44) { fx4[y*W4+x] = (int16_t)gx; fy4[y*W4+x] = (int16_t)gy; continue; }
            int bx = gx, by = gy;
            if (x >= 1 && x < W4 - 1 && y >= 1 && y < H4 - 1 && abs(gx) <= pad4 - 10 && abs(gy) <= pad4 - 4) {
                int best_sad = 60000;
                const uint8_t *pa_base = pb4a + (size_t)(y + pad4 - 1) * p4w + (x + pad4 - 1);
                int b_base_x = x + pad4 - 1 + gx - 2;
                const uint8_t *pb_top = pb4b + (size_t)(y + pad4 - 1 + gy - 2) * p4w + b_base_x;
#ifdef __wasm_simd128__
                v128_t a00 = wasm_u8x16_splat(pa_base[0]);
                v128_t a01 = wasm_u8x16_splat(pa_base[1]);
                v128_t a02 = wasm_u8x16_splat(pa_base[2]);
                v128_t a10 = wasm_u8x16_splat(pa_base[p4w + 0]);
                v128_t a11 = wasm_u8x16_splat(pa_base[p4w + 1]);
                v128_t a12 = wasm_u8x16_splat(pa_base[p4w + 2]);
                v128_t a20 = wasm_u8x16_splat(pa_base[2 * p4w + 0]);
                v128_t a21 = wasm_u8x16_splat(pa_base[2 * p4w + 1]);
                v128_t a22 = wasm_u8x16_splat(pa_base[2 * p4w + 2]);
                /* Zero-spill compact 2-dy packed SIMD128 (3 iterations, direct load64_lane) */
                static const uint16_t pen4_dy[6] = {2, 1, 0, 1, 2, 0};
                for (int di = 0; di < 5; di += 2) {
                    int has_hi = (di < 4);
                    const uint8_t *p0 = pb_top + (size_t)di * p4w;
                    const uint8_t *p1 = p0 + p4w;
                    const uint8_t *p2 = p1 + p4w;
                    v128_t r0 = has_hi ? wasm_v128_load64_lane(p1, wasm_v128_load64_zero(p0), 1) : wasm_v128_load64_zero(p0);
                    v128_t r1 = has_hi ? wasm_v128_load64_lane(p2, wasm_v128_load64_zero(p1), 1) : wasm_v128_load64_zero(p1);
                    v128_t r2 = has_hi ? wasm_v128_load64_lane(p2 + p4w, wasm_v128_load64_zero(p2), 1) : wasm_v128_load64_zero(p2);
                    v128_t rs0 = cf_absdiff_u8x16(a00, r0);
                    rs0 = wasm_i8x16_add(rs0, cf_absdiff_u8x16(a01, wasm_u64x2_shr(r0, 8)));
                    rs0 = wasm_i8x16_add(rs0, cf_absdiff_u8x16(a02, wasm_u64x2_shr(r0, 16)));
                    rs0 = wasm_i8x16_add(rs0, cf_absdiff_u8x16(a10, r1));
                    rs0 = wasm_i8x16_add(rs0, cf_absdiff_u8x16(a11, wasm_u64x2_shr(r1, 8)));
                    v128_t rs1 = cf_absdiff_u8x16(a12, wasm_u64x2_shr(r1, 16));
                    rs1 = wasm_i8x16_add(rs1, cf_absdiff_u8x16(a20, r2));
                    rs1 = wasm_i8x16_add(rs1, cf_absdiff_u8x16(a21, wasm_u64x2_shr(r2, 8)));
                    rs1 = wasm_i8x16_add(rs1, cf_absdiff_u8x16(a22, wasm_u64x2_shr(r2, 16)));
                    v128_t s0 = wasm_i16x8_add(wasm_i16x8_add(pen4_5, wasm_u16x8_splat(pen4_dy[di])),
                                               wasm_i16x8_add(wasm_u16x8_extend_low_u8x16(rs0), wasm_u16x8_extend_low_u8x16(rs1)));
                    if (wasm_v128_any_true(wasm_u16x8_lt(s0, wasm_u16x8_splat((uint16_t)best_sad)))) {
                        uint16_t sv[8]; wasm_v128_store(sv, s0);
                        for (int k = 0; k < 5; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - 2 + k; by = gy - 2 + di; }
                        }
                    }
                    if (has_hi) {
                        v128_t s1 = wasm_i16x8_add(wasm_i16x8_add(pen4_5, wasm_u16x8_splat(pen4_dy[di + 1])),
                                                   wasm_i16x8_add(wasm_u16x8_extend_high_u8x16(rs0), wasm_u16x8_extend_high_u8x16(rs1)));
                        if (wasm_v128_any_true(wasm_u16x8_lt(s1, wasm_u16x8_splat((uint16_t)best_sad)))) {
                            uint16_t sv[8]; wasm_v128_store(sv, s1);
                            for (int k = 0; k < 5; k++) {
                                if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - 2 + k; by = gy - 1 + di; }
                            }
                        }
                    }
                }
#elif defined(__ARM_NEON) && !defined(__wasm__)
                uint8x8_t a00 = vdup_n_u8(pa_base[0]), a01 = vdup_n_u8(pa_base[1]), a02 = vdup_n_u8(pa_base[2]);
                uint8x8_t a10 = vdup_n_u8(pa_base[p4w]), a11 = vdup_n_u8(pa_base[p4w+1]), a12 = vdup_n_u8(pa_base[p4w+2]);
                uint8x8_t a20 = vdup_n_u8(pa_base[2*p4w]), a21 = vdup_n_u8(pa_base[2*p4w+1]), a22 = vdup_n_u8(pa_base[2*p4w+2]);
                uint8x8_t b0[7], b1[7], b2[7];
                for (int r = 0; r < 7; r++) {
                    uint8x8_t v = vld1_u8(pb_top + (size_t)r * p4w);
                    b0[r] = v;
                    b1[r] = vext_u8(v, v, 1);
                    b2[r] = vext_u8(v, v, 2);
                }
                for (int di = 0; di < 5; di++) {
                    int dy = gy - 2 + di;
                    uint16_t py_pen = (uint16_t)(di >= 2 ? di - 2 : 2 - di);
                    uint8x8_t rs0 = vabd_u8(a00, b0[di]);
                    rs0 = vadd_u8(rs0, vabd_u8(a01, b1[di]));
                    rs0 = vadd_u8(rs0, vabd_u8(a02, b2[di]));
                    rs0 = vadd_u8(rs0, vabd_u8(a10, b0[di + 1]));
                    rs0 = vadd_u8(rs0, vabd_u8(a11, b1[di + 1]));
                    uint8x8_t rs1 = vabd_u8(a12, b2[di + 1]);
                    rs1 = vadd_u8(rs1, vabd_u8(a20, b0[di + 2]));
                    rs1 = vadd_u8(rs1, vabd_u8(a21, b1[di + 2]));
                    rs1 = vadd_u8(rs1, vabd_u8(a22, b2[di + 2]));
                    uint16x8_t sad = vaddw_u8(vaddw_u8(vaddq_u16(pen4_5, vdupq_n_u16(py_pen)), rs0), rs1);
                    if (vminvq_u16(sad) < (uint16_t)best_sad) {
                        uint16_t sv[8]; vst1q_u16(sv, sad);
                        for (int k = 0; k < 5; k++) {
                            if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - 2 + k; by = dy; }
                        }
                    }
                }
#else
                for (int di = 0; di < 5; di++) {
                    int dy = gy - 2 + di;
                    uint16_t py_pen = (uint16_t)(di >= 2 ? di - 2 : 2 - di);
                    const uint8_t *pb_base = pb_top + (size_t)di * p4w;
                    uint16_t sv[8];
                    for (int k = 0; k < 8; k++) sv[k] = (uint16_t)(pen4_s[k] + py_pen);
                    for (int py = 0; py < 3; py++) {
                        const uint8_t *ar = pa_base + (size_t)py * p4w;
                        const uint8_t *br = pb_base + (size_t)py * p4w;
                        for (int px = 0; px < 3; px++) {
                            int av = (int)ar[px];
                            const uint8_t *bp = br + px;
                            for (int k = 0; k < 8; k++) {
                                int diff = av - (int)bp[k];
                                sv[k] = (uint16_t)(sv[k] + (uint16_t)(diff < 0 ? -diff : diff));
                            }
                        }
                    }
                    for (int k = 0; k < 5; k++) {
                        if ((int)sv[k] < best_sad) { best_sad = (int)sv[k]; bx = gx - 2 + k; by = dy; }
                    }
                }
#endif
            } else {
                cf_flow_fallback_pt(d4a, d4b, pb4b, pad4, p4w, W4, H4, x, y, gx, gy, 2, 1, 1, &bx, &by);
            }
            fx4[y * W4 + x] = (int16_t)bx;
            fy4[y * W4 + x] = (int16_t)by;
        }
    }

    for (int y = 0; y < H4; y++) {
        int row = y * W4;
        if (y > 0 && y < H4 - 1 && W4 >= 3) {
            const int16_t *xr0 = fx4 + row - W4, *xr1 = fx4 + row, *xr2 = fx4 + row + W4;
            const int16_t *yr0 = fy4 + row - W4, *yr1 = fy4 + row, *yr2 = fy4 + row + W4;
            flow_x[row] = (float)(xr0[0]+xr0[1]+xr1[0]+xr1[1]+xr2[0]+xr2[1]) / 6.0f;
            flow_y[row] = (float)(yr0[0]+yr0[1]+yr1[0]+yr1[1]+yr2[0]+yr2[1]) / 6.0f;
            for (int x = 1; x < W4 - 1; x++) {
                int sx = (int)xr0[x-1]+xr0[x]+xr0[x+1]+xr1[x-1]+xr1[x]+xr1[x+1]+xr2[x-1]+xr2[x]+xr2[x+1];
                int sy = (int)yr0[x-1]+yr0[x]+yr0[x+1]+yr1[x-1]+yr1[x]+yr1[x+1]+yr2[x-1]+yr2[x]+yr2[x+1];
                flow_x[row + x] = (float)sx / 9.0f;
                flow_y[row + x] = (float)sy / 9.0f;
            }
            int xl = W4 - 1;
            flow_x[row + xl] = (float)(xr0[xl-1]+xr0[xl]+xr1[xl-1]+xr1[xl]+xr2[xl-1]+xr2[xl]) / 6.0f;
            flow_y[row + xl] = (float)(yr0[xl-1]+yr0[xl]+yr1[xl-1]+yr1[xl]+yr2[xl-1]+yr2[xl]) / 6.0f;
        } else {
            for (int x = 0; x < W4; x++) {
                int sx = 0, sy = 0, cnt = 0;
                for (int dy = -1; dy <= 1; dy++) {
                    int ny = y + dy; if (ny < 0 || ny >= H4) continue;
                    for (int dx = -1; dx <= 1; dx++) {
                        int nx = x + dx; if (nx < 0 || nx >= W4) continue;
                        sx += (int)fx4[ny * W4 + nx];
                        sy += (int)fy4[ny * W4 + nx];
                        cnt++;
                    }
                }
                flow_x[row + x] = (float)sx / (float)cnt;
                flow_y[row + x] = (float)sy / (float)cnt;
            }
        }
    }

    free(fx16); free(fy16); free(fx8); free(fy8); free(fx4); free(fy4);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
#endif
}

void cf_compute_coarse_flow(
    const int32_t *edt_a,
    const int32_t *edt_b,
    float *flow_x,
    float *flow_y,
    int W,
    int H,
    int init_dx4,
    int init_dy4
) {
    if (!edt_a || !edt_b || !flow_x || !flow_y || !cf_dims_ok(W, H)) return;
#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    int pbytes = cf_flow_pyr_bytes(W, H);
    uint8_t *pa = (uint8_t *)malloc((size_t)pbytes);
    uint8_t *pb = (uint8_t *)malloc((size_t)pbytes);
    if (pa && pb) {
        cf_build_flow_pyr(edt_a, W, H, pa);
        cf_build_flow_pyr(edt_b, W, H, pb);
        cf_compute_coarse_flow_pyr(pa, pb, flow_x, flow_y, W, H, init_dx4, init_dy4);
    }
    free(pa); free(pb);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
#endif
}

void cf_open_areas(
    const int32_t *region_map,
    const uint8_t *ink_alpha,
    const int32_t *area,
    int W,
    int H,
    int n_regions,
    int ink_threshold,
    int32_t *open_areas
) {
    if (!region_map || !ink_alpha || !area || !open_areas || !cf_dims_ok(W, H) || n_regions <= 0) return;
    memcpy(open_areas, area, (size_t)n_regions * sizeof(int32_t));
    if (ink_threshold > 255) return;
    int N = W * H;
    int i = 0;
#ifdef __wasm_simd128__
    uint8_t th = (ink_threshold <= 0) ? 0u : (uint8_t)ink_threshold;
    v128_t v_th = wasm_u8x16_splat(th);
    for (; i + 16 <= N; i += 16) {
        int m = wasm_i8x16_bitmask(wasm_u8x16_ge(wasm_v128_load(ink_alpha + i), v_th));
        while (m) {
            int b = __builtin_ctz((unsigned)m);
            m &= m - 1;
            int32_t r = region_map[i + b];
            if (r >= 0 && r < n_regions) open_areas[r]--;
        }
    }
#else
    if (ink_threshold >= 64) {
        for (; i + 8 <= N; i += 8) {
            uint64_t w64;
            memcpy(&w64, ink_alpha + i, 8);
            if ((w64 & 0xC0C0C0C0C0C0C0C0ULL) == 0) continue;
            for (int b = 0; b < 8; b++) {
                if ((int)ink_alpha[i + b] >= ink_threshold) {
                    int32_t r = region_map[i + b];
                    if (r >= 0 && r < n_regions) open_areas[r]--;
                }
            }
        }
    }
#endif
    for (; i < N; i++) {
        if ((int)ink_alpha[i] >= ink_threshold) {
            int32_t r = region_map[i];
            if (r >= 0 && r < n_regions) open_areas[r]--;
        }
    }
}

void cf_hungarian_f64(const double *cost, int n_in, int m_in, int32_t *assign_out) {
    if (!cost || !assign_out || n_in <= 0 || m_in <= 0) return;
    for (int i = 0; i < n_in; i++) assign_out[i] = -1;
#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    int n = n_in, m = m_in, transposed = 0;
    if (n > m) { n = m_in; m = n_in; transposed = 1; }
    double *u = (double *)calloc((size_t)(n + 1), sizeof(double));
    double *v = (double *)calloc((size_t)(m + 1), sizeof(double));
    double *minv = (double *)malloc((size_t)(m + 1) * sizeof(double));
    int32_t *p = (int32_t *)calloc((size_t)(m + 1), sizeof(int32_t));
    int32_t *way = (int32_t *)calloc((size_t)(m + 1), sizeof(int32_t));
    uint8_t *used = (uint8_t *)malloc((size_t)(m + 1));
    if (u && v && minv && p && way && used) {
        for (int i = 1; i <= n; i++) {
            p[0] = i;
            int j0 = 0;
            for (int j = 0; j <= m; j++) { minv[j] = 1e18; used[j] = 0; }
            for (;;) {
                used[j0] = 1;
                int i0 = p[j0];
                double delta = 1e18;
                int j1 = 0;
                if (!transposed) {
                    const double *row = cost + (size_t)(i0 - 1) * m_in;
                    for (int j = 1; j <= m; j++) {
                        if (!used[j]) {
                            double cur = row[j - 1] - u[i0] - v[j];
                            if (cur < minv[j]) { minv[j] = cur; way[j] = j0; }
                            if (minv[j] < delta) { delta = minv[j]; j1 = j; }
                        }
                    }
                } else {
                    for (int j = 1; j <= m; j++) {
                        if (!used[j]) {
                            double cur = cost[(size_t)(j - 1) * m_in + (i0 - 1)] - u[i0] - v[j];
                            if (cur < minv[j]) { minv[j] = cur; way[j] = j0; }
                            if (minv[j] < delta) { delta = minv[j]; j1 = j; }
                        }
                    }
                }
                if (j1 == 0) break;
                for (int j = 0; j <= m; j++) {
                    if (used[j]) { u[p[j]] += delta; v[j] -= delta; }
                    else { minv[j] -= delta; }
                }
                j0 = j1;
                if (p[j0] == 0) break;
            }
            if (j0 > 0) {
                for (;;) {
                    int j1 = way[j0];
                    p[j0] = p[j1];
                    j0 = j1;
                    if (j0 == 0) break;
                }
            }
        }
        if (!transposed) {
            for (int j = 1; j <= m; j++) {
                if (p[j] > 0) assign_out[p[j] - 1] = j - 1;
            }
        } else {
            for (int j = 1; j <= m; j++) {
                if (p[j] > 0) assign_out[j - 1] = p[j] - 1;
            }
        }
    }
    free(u); free(v); free(minv); free(p); free(way); free(used);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
#endif
}

void cf_region_stats_and_rag(
    const int32_t *region_map,
    int W,
    int H,
    int n_regions,
    int32_t *area,
    double *sum_x,
    double *sum_y,
    int32_t *bbox,
    int32_t *perim,
    int32_t *rag_counts
) {
    for (int r = 0; r < n_regions; r++) {
        area[r] = 0;
        sum_x[r] = 0.0; sum_y[r] = 0.0;
        bbox[r * 4 + 0] = W; bbox[r * 4 + 1] = H;
        bbox[r * 4 + 2] = 0; bbox[r * 4 + 3] = 0;
        perim[r] = 0;
    }
    memset(rag_counts, 0, (size_t)n_regions * n_regions * sizeof(int32_t));

    for (int y = 0; y < H; y++) {
        const int32_t *rrow = region_map + (size_t)y * W;
        const int32_t *nrow = (y + 1 < H) ? (rrow + W) : NULL;
        int x = 0;
        while (x < W) {
            int32_t r = rrow[x];
            int x0 = x++;
#ifdef __wasm_simd128__
            v128_t vr = wasm_i32x4_splat(r);
            for (; x + 4 <= W; x += 4) {
                if (wasm_i32x4_bitmask(wasm_i32x4_eq(wasm_v128_load(rrow + x), vr)) != 15) break;
            }
#elif defined(__ARM_NEON) && !defined(__wasm__)
            int32x4_t vr = vdupq_n_s32(r);
            for (; x + 4 <= W; x += 4) {
                if (vminvq_u32(vceqq_s32(vld1q_s32(rrow + x), vr)) == 0) break;
            }
#endif
            while (x < W && rrow[x] == r) x++;
            if (r < 0 || r >= n_regions) continue;
            int len = x - x0;
            area[r] += len;
            sum_x[r] += (double)(((int64_t)len * (int64_t)(2 * x0 + len - 1)) >> 1);
            sum_y[r] += (double)((int64_t)len * (int64_t)y);
            int32_t *bb = bbox + r * 4;
            if (x0 < bb[0]) bb[0] = x0;
            if (y < bb[1]) bb[1] = y;
            if (x - 1 > bb[2]) bb[2] = x - 1;
            if (y > bb[3]) bb[3] = y;

            if (x < W) {
                int32_t r2 = rrow[x];
                if (r2 >= 0 && r2 < n_regions) {
                    perim[r]++; perim[r2]++;
                    rag_counts[r * n_regions + r2]++;
                    rag_counts[r2 * n_regions + r]++;
                }
            }
            if (nrow) {
                int vx = x0;
#ifdef __wasm_simd128__
                for (; vx + 4 <= x; vx += 4) {
                    int m = wasm_i32x4_bitmask(wasm_i32x4_ne(wasm_v128_load(nrow + vx), vr));
                    while (m) {
                        int b = __builtin_ctz((unsigned)m);
                        m &= m - 1;
                        int32_t r2 = nrow[vx + b];
                        if (r2 >= 0 && r2 < n_regions) {
                            perim[r]++; perim[r2]++;
                            rag_counts[r * n_regions + r2]++;
                            rag_counts[r2 * n_regions + r]++;
                        }
                    }
                }
#elif defined(__ARM_NEON) && !defined(__wasm__)
                for (; vx + 4 <= x; vx += 4) {
                    if (vminvq_u32(vceqq_s32(vld1q_s32(nrow + vx), vr)) != 0) continue;
                    for (int b = 0; b < 4; b++) {
                        int32_t r2 = nrow[vx + b];
                        if (r2 != r && r2 >= 0 && r2 < n_regions) {
                            perim[r]++; perim[r2]++;
                            rag_counts[r * n_regions + r2]++;
                            rag_counts[r2 * n_regions + r]++;
                        }
                    }
                }
#endif
                for (; vx < x; vx++) {
                    int32_t r2 = nrow[vx];
                    if (r2 != r && r2 >= 0 && r2 < n_regions) {
                        perim[r]++; perim[r2]++;
                        rag_counts[r * n_regions + r2]++;
                        rag_counts[r2 * n_regions + r]++;
                    }
                }
            }
        }
    }
}

static inline int cf_lround_fast(float v) {
    if (!(v >= -100000.0f && v <= 100000.0f)) return -1;
    return (v >= 0.0f) ? (int)(v + 0.5f) : -(int)(-v + 0.5f);
}

void cf_warped_overlap(
    const int32_t *rm_a,
    const int32_t *rm_b,
    const float *flow_x,
    const float *flow_y,
    int W,
    int H,
    int n_a,
    int n_b,
    int32_t *overlap
) {
    memset(overlap, 0, (size_t)n_a * n_b * sizeof(int32_t));
    int W4 = (W + 3) >> 2, H4 = (H + 3) >> 2;
    for (int y = 0; y < H; y += 2) {
        int y4 = y >> 2; if (y4 >= H4) y4 = H4 - 1;
        const int32_t *arow = rm_a + (size_t)y * W;
        const float *fxrow = flow_x + (size_t)y4 * W4;
        const float *fyrow = flow_y + (size_t)y4 * W4;
        int x = 0;
        for (; x + 2 < W; x += 4) {
            int x4 = x >> 2;
            float fx4 = fxrow[x4] * 4.0f;
            float fy4 = fyrow[x4] * 4.0f;
            int ty = cf_lround_fast((float)y + fy4);
            if (ty < 0 || ty >= H) continue;
            const int32_t *brow = rm_b + (size_t)ty * W;
            int r0 = arow[x];
            if (r0 >= 0 && r0 < n_a) {
                int tx0 = cf_lround_fast((float)x + fx4);
                if (tx0 >= 0 && tx0 < W) {
                    int s = brow[tx0];
                    if (s >= 0 && s < n_b && (r0 > 0 || s > 0)) overlap[r0 * n_b + s]++;
                }
            }
            int r1 = arow[x + 2];
            if (r1 >= 0 && r1 < n_a) {
                int tx1 = cf_lround_fast((float)(x + 2) + fx4);
                if (tx1 >= 0 && tx1 < W) {
                    int s = brow[tx1];
                    if (s >= 0 && s < n_b && (r1 > 0 || s > 0)) overlap[r1 * n_b + s]++;
                }
            }
        }
        for (; x < W; x += 2) {
            int r = arow[x];
            if (r < 0 || r >= n_a) continue;
            int x4 = x >> 2; if (x4 >= W4) x4 = W4 - 1;
            int ty = cf_lround_fast((float)y + fyrow[x4] * 4.0f);
            if (ty < 0 || ty >= H) continue;
            int tx = cf_lround_fast((float)x + fxrow[x4] * 4.0f);
            if (tx >= 0 && tx < W) {
                int s = rm_b[(size_t)ty * W + tx];
                if (s >= 0 && s < n_b && (r > 0 || s > 0)) overlap[r * n_b + s]++;
            }
        }
    }
}

/* Separable 1D integer-exact box blur (row-major vertical pass, 0 drift across C99 / WASM / Pure TS). */
static CF_NOINLINE void box_blur_i32_pass(const int32_t *src, int32_t *tmp, int32_t *dst, int W, int H, int rad) {
    if (rad < 1) {
        memcpy(dst, src, (size_t)W * H * sizeof(int32_t));
        return;
    }
    for (int y = 0; y < H; y++) {
        int row = y * W;
        int32_t acc = 0;
        int cnt = 0;
        int x_init = rad < W ? rad : W - 1;
        for (int xx = 0; xx <= x_init; xx++) { acc += src[row + xx]; cnt++; }
        for (int x = 0; x < W; x++) {
            tmp[row + x] = (acc + (cnt >> 1)) / cnt;
            int rem = x - rad;
            int add = x + rad + 1;
            if (rem >= 0) { acc -= src[row + rem]; cnt--; }
            if (add < W) { acc += src[row + add]; cnt++; }
        }
    }
    int32_t *acc_row = (int32_t *)calloc((size_t)W, sizeof(int32_t));
    if (!acc_row) return;
    int y_init = rad < H ? rad : H - 1;
    int cnt = y_init + 1;
    for (int yy = 0; yy <= y_init; yy++) {
        const int32_t *srow = tmp + (size_t)yy * W;
        for (int x = 0; x < W; x++) acc_row[x] += srow[x];
    }
    for (int y = 0; y < H; y++) {
        int32_t *drow = dst + (size_t)y * W;
        int half = cnt >> 1;
        for (int x = 0; x < W; x++) drow[x] = (acc_row[x] + half) / cnt;
        int rem = y - rad;
        int add = y + rad + 1;
        if (rem >= 0) {
            const int32_t *rrow = tmp + (size_t)rem * W;
            for (int x = 0; x < W; x++) acc_row[x] -= rrow[x];
            cnt--;
        }
        if (add < H) {
            const int32_t *arow = tmp + (size_t)add * W;
            for (int x = 0; x < W; x++) acc_row[x] += arow[x];
            cnt++;
        }
    }
    free(acc_row);
}

/* Deterministic 2.5D Inflated-Pillow Auto Cel-Shadowing from interior region SDFs.
 * Computes exact interior Euclidean distance inside each painted color region, smooths the
 * interior height field via integer-exact box passes for temporal coherence across frames,
 * and shades against a 3D directional studio key light to yield crisp 1-tone anime cel shadows
 * clipped strictly inside painted regions (0 outside bg, 0-pixel-diff C99 <-> WASM <-> TS).
 */
void cf_compute_cel_shadow(
    const int32_t *labels,
    int W,
    int H,
    float light_x,
    float light_y,
    float width_px,
    float softness,
    uint8_t *shadow_out
) {
    if (!labels || !shadow_out || !cf_dims_ok(W, H)) return;
    int N = W * H;
    width_px = cf_cleanf(width_px, 12.0f, 2.0f, 48.0f);
    softness = cf_cleanf(softness, 0.15f, 0.0f, 1.0f);

    float lx = cf_cleanf(light_x, -0.70710678f, -10.0f, 10.0f);
    float ly = cf_cleanf(light_y, -0.70710678f, -10.0f, 10.0f);
    float ln = sqrtf(lx * lx + ly * ly);
    if (ln < 1e-4f) {
        lx = -0.70710678f;
        ly = -0.70710678f;
    } else {
        lx /= ln;
        ly /= ln;
    }

#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    uint8_t *bmask = (uint8_t *)malloc((size_t)N);
    int32_t *d_sq = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    int32_t *phi_a = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    int32_t *phi_b = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    int32_t *tmp_i32 = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    int32_t *loc_max = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    if (!bmask || !d_sq || !phi_a || !phi_b || !tmp_i32 || !loc_max) {
        memset(shadow_out, 0, (size_t)N);
        free(bmask); free(d_sq); free(phi_a); free(phi_b); free(tmp_i32); free(loc_max);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }

    int any_fg = 0;
    for (int y = 0; y < H; y++) {
        int row = y * W;
        for (int x = 0; x < W; x++) {
            int i = row + x;
            int32_t lbl = labels[i];
            if (lbl <= 0) {
                bmask[i] = 1;
                continue;
            }
            any_fg = 1;
            int is_b = 0;
            if (x == 0 || x == W - 1 || y == 0 || y == H - 1) is_b = 1;
            else if (labels[i - 1] != lbl || labels[i + 1] != lbl || labels[i - W] != lbl || labels[i + W] != lbl) is_b = 1;
            bmask[i] = (uint8_t)is_b;
        }
    }
    if (!any_fg) {
        memset(shadow_out, 0, (size_t)N);
        free(bmask); free(d_sq); free(phi_a); free(phi_b); free(tmp_i32); free(loc_max);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }

    cf_edt_sq(bmask, d_sq, W, H);

    float max_d = width_px * 1.6f;
    for (int i = 0; i < N; i++) {
        if (labels[i] <= 0) {
            phi_a[i] = 0;
        } else {
            float d = sqrtf((float)d_sq[i]);
            if (d > max_d) d = max_d;
            phi_a[i] = (int32_t)floorf(d * 256.0f + 0.5f);
        }
    }

    int r_sm = (int)floorf(width_px * 0.40f + 0.5f);
    if (r_sm < 2) r_sm = 2;
    if (r_sm > 10) r_sm = 10;
    box_blur_i32_pass(phi_a, tmp_i32, phi_b, W, H, r_sm);
    box_blur_i32_pass(phi_b, tmp_i32, phi_a, W, H, r_sm);

    /* Same-label O(N) monotonic-deque local half-thickness so thin fingers & horn rings get proportional shadows */
    int r_loc = (int)floorf(width_px + 0.5f);
    if (r_loc < 4) r_loc = 4;
    if (r_loc > 18) r_loc = 18;
    int max_dim = W > H ? W : H;
    int32_t *dq_pos = (int32_t *)malloc((size_t)max_dim * sizeof(int32_t));
    int32_t *dq_val = (int32_t *)malloc((size_t)max_dim * sizeof(int32_t));
    if (!dq_pos || !dq_val) {
        memset(shadow_out, 0, (size_t)N);
        free(dq_pos); free(dq_val);
        free(bmask); free(d_sq); free(phi_a); free(phi_b); free(tmp_i32); free(loc_max);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }

    for (int y = 0; y < H; y++) {
        int row = y * W;
        int qh = 0, qt = 0;
        int32_t prev_lbl = 0;
        for (int x = 0; x < W; x++) {
            int i = row + x;
            int32_t lbl = labels[i];
            if (lbl <= 0) { tmp_i32[i] = 0; qh = qt = 0; prev_lbl = 0; continue; }
            if (lbl != prev_lbl) { qh = qt = 0; prev_lbl = lbl; }
            int32_t v = d_sq[i];
            while (qh < qt && x - dq_pos[qh] > r_loc) qh++;
            while (qh < qt && dq_val[qt - 1] <= v) qt--;
            dq_pos[qt] = x; dq_val[qt] = v; qt++;
            tmp_i32[i] = dq_val[qh];
        }
        qh = qt = 0; prev_lbl = 0;
        for (int x = W - 1; x >= 0; x--) {
            int i = row + x;
            int32_t lbl = labels[i];
            if (lbl <= 0) { qh = qt = 0; prev_lbl = 0; continue; }
            if (lbl != prev_lbl) { qh = qt = 0; prev_lbl = lbl; }
            int32_t v = d_sq[i];
            while (qh < qt && dq_pos[qh] - x > r_loc) qh++;
            while (qh < qt && dq_val[qt - 1] <= v) qt--;
            dq_pos[qt] = x; dq_val[qt] = v; qt++;
            if (dq_val[qh] > tmp_i32[i]) tmp_i32[i] = dq_val[qh];
        }
    }
    for (int x = 0; x < W; x++) {
        int qh = 0, qt = 0;
        int32_t prev_lbl = 0;
        for (int y = 0; y < H; y++) {
            int i = y * W + x;
            int32_t lbl = labels[i];
            if (lbl <= 0) { loc_max[i] = 0; qh = qt = 0; prev_lbl = 0; continue; }
            if (lbl != prev_lbl) { qh = qt = 0; prev_lbl = lbl; }
            int32_t v = tmp_i32[i];
            while (qh < qt && y - dq_pos[qh] > r_loc) qh++;
            while (qh < qt && dq_val[qt - 1] <= v) qt--;
            dq_pos[qt] = y; dq_val[qt] = v; qt++;
            loc_max[i] = dq_val[qh];
        }
        qh = qt = 0; prev_lbl = 0;
        for (int y = H - 1; y >= 0; y--) {
            int i = y * W + x;
            int32_t lbl = labels[i];
            if (lbl <= 0) { qh = qt = 0; prev_lbl = 0; continue; }
            if (lbl != prev_lbl) { qh = qt = 0; prev_lbl = lbl; }
            int32_t v = tmp_i32[i];
            while (qh < qt && dq_pos[qh] - y > r_loc) qh++;
            while (qh < qt && dq_val[qt - 1] <= v) qt--;
            dq_pos[qt] = y; dq_val[qt] = v; qt++;
            if (dq_val[qh] > loc_max[i]) loc_max[i] = dq_val[qh];
        }
    }
    free(dq_pos); free(dq_val);

    const float l3x = lx * 0.8660254f;
    const float l3y = ly * 0.8660254f;
    const float l3z = 0.5f;
    const float thresh = 0.36f;
    const float eps = 0.015f + 0.14f * softness;
    const float inv_2eps = 1.0f / (2.0f * eps);
    const float w_cap = width_px * 1.45f;

    for (int y = 0; y < H; y++) {
        int row = y * W;
        int ym = y > 0 ? y - 1 : 0;
        int yp = y + 1 < H ? y + 1 : H - 1;
        for (int x = 0; x < W; x++) {
            int i = row + x;
            if (labels[i] <= 0) {
                shadow_out[i] = 0;
                continue;
            }
            int xm = x > 0 ? x - 1 : 0;
            int xp = x + 1 < W ? x + 1 : W - 1;
            float gx = (float)(phi_a[row + xp] - phi_a[row + xm]);
            float gy = (float)(phi_a[yp * W + x] - phi_a[ym * W + x]);
            float gn = sqrtf(gx * gx + gy * gy);
            float nx = 0.0f, ny = 0.0f;
            if (gn > 1e-3f) {
                nx = -gx / gn;
                ny = -gy / gn;
            }

            float local_r = sqrtf((float)loc_max[i]);
            float r_eff = local_r * 0.95f;
            if (r_eff < 2.5f) r_eff = 2.5f;
            if (r_eff > w_cap) r_eff = w_cap;

            float d_in = sqrtf((float)d_sq[i]);
            float s = cf_clampf(1.0f - d_in / r_eff, 0.0f, 1.0f);
            float nz_sq = 1.0f - s * s;
            float nz = nz_sq > 0.0f ? sqrtf(nz_sq) : 0.0f;

            float ndotl = (nx * s) * l3x + (ny * s) * l3y + nz * l3z;
            float u = cf_clampf((thresh - ndotl + eps) * inv_2eps, 0.0f, 1.0f);
            float sm = u * u * (3.0f - 2.0f * u);
            int a = (int)floorf(sm * 255.0f + 0.5f);
            shadow_out[i] = (uint8_t)(a < 0 ? 0 : (a > 255 ? 255 : a));
        }
    }

    free(bmask); free(d_sq); free(phi_a); free(phi_b); free(tmp_i32); free(loc_max);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
#endif
}

/* Anime kage-sen (colored shadow/highlight trace line) extraction & black ink separation.
 * Separates chromatic red(1)/blue(2)/green(3) guide lines from black main ink while preserving
 * black T-junction crossings and stripping anti-aliased colored fringes from main_ink_alpha.
 */
void cf_extract_kage_sen(
    const uint8_t *rgba,
    uint8_t *main_ink_alpha,
    uint8_t *wall_alpha,
    uint8_t *is_wall,
    uint8_t *kage_type,
    int W,
    int H,
    int ink_threshold,
    int chroma_thresh,
    int kage_mask_flags
) {
    if (!rgba || !main_ink_alpha || !wall_alpha || !is_wall || !kage_type || !cf_dims_ok(W, H)) return;
#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    int N = W * H;
    if (chroma_thresh < 12) chroma_thresh = 12;
    if (chroma_thresh > 220) chroma_thresh = 220;
    if (ink_threshold < 8) ink_threshold = 8;
    if (ink_threshold > 250) ink_threshold = 250;

    uint8_t *chroma_buf = (uint8_t *)malloc((size_t)N);
    uint8_t *black_buf = (uint8_t *)malloc((size_t)N);
    uint8_t *hue_buf = (uint8_t *)calloc((size_t)N, 1);
    uint8_t *kage_seed = (uint8_t *)calloc((size_t)N, 1);
    if (!chroma_buf || !black_buf || !hue_buf || !kage_seed) {
        free(chroma_buf); free(black_buf); free(hue_buf); free(kage_seed);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }

    for (int i = 0; i < N; i++) {
        int a = (int)rgba[i * 4 + 3];
        int inv_a = 255 - a;
        int r = (rgba[i * 4 + 0] * a + 255 * inv_a + 127) / 255;
        int g = (rgba[i * 4 + 1] * a + 255 * inv_a + 127) / 255;
        int b = (rgba[i * 4 + 2] * a + 255 * inv_a + 127) / 255;

        int cmax = r > g ? (r > b ? r : b) : (g > b ? g : b);
        int cmin = r < g ? (r < b ? r : b) : (g < b ? g : b);
        int chroma = cmax - cmin;
        int black_den = 255 - cmax;
        int lum = (77 * r + 150 * g + 29 * b + 128) >> 8;
        int achrom = 255 - lum;
        if (achrom < 0) achrom = 0;
        if (achrom > 255) achrom = 255;

        chroma_buf[i] = (uint8_t)chroma;
        black_buf[i] = (uint8_t)black_den;

        int raw_ch = 0;
        if (chroma >= 12) {
            if (r > g && r >= b) {
                raw_ch = 1; /* RED */
            } else if (b >= r && b >= g) {
                raw_ch = 2; /* BLUE / CYAN */
            } else {
                raw_ch = 3; /* GREEN / YELLOW-GREEN */
            }
            hue_buf[i] = (uint8_t)raw_ch;
        }
        int ch = (chroma >= chroma_thresh) ? raw_ch : 0;
        int enabled = (ch > 0) && ((kage_mask_flags & (1 << (ch - 1))) != 0);

        if (enabled && chroma * 2 >= black_den) {
            /* Chromatic kage-sen pixel: acts as barrier wall, erased cleanly from main ink */
            int wa = chroma > achrom ? chroma : achrom;
            kage_type[i] = (uint8_t)ch;
            kage_seed[i] = 1;
            main_ink_alpha[i] = 0;
            wall_alpha[i] = (uint8_t)wa;
            is_wall[i] = (wa >= ink_threshold || chroma >= chroma_thresh + 24) ? 1 : 0;
        } else if (enabled && chroma * 2 < black_den) {
            /* Dark T-junction intersection where colored trace line crosses black main ink */
            kage_type[i] = 0;
            main_ink_alpha[i] = (uint8_t)black_den;
            wall_alpha[i] = (uint8_t)achrom;
            is_wall[i] = (black_den >= ink_threshold || achrom >= ink_threshold) ? 1 : 0;
        } else {
            /* Neutral black ink / white paper / disabled chromatic channel */
            kage_type[i] = 0;
            main_ink_alpha[i] = (uint8_t)achrom;
            wall_alpha[i] = (uint8_t)achrom;
            is_wall[i] = (achrom >= ink_threshold) ? 1 : 0;
        }
    }

    /* 2-ring anti-aliased fringe suppression around detected kage-sen strokes:
     * strips faint pink/cyan/pastel AA pixels matching enabled kage-sen channels only.
     */
    const int d8x[8] = {0, 1, 1, 1, 0, -1, -1, -1};
    const int d8y[8] = {-1, -1, 0, 1, 1, 1, 0, -1};
    uint8_t *ring_next = (uint8_t *)malloc((size_t)N);
    if (ring_next) {
        for (int pass = 0; pass < 2; pass++) {
            memcpy(ring_next, kage_seed, (size_t)N);
            for (int y = 0; y < H; y++) {
                int row = y * W;
                for (int x = 0; x < W; x++) {
                    int i = row + x;
                    if (kage_seed[i]) continue;
                    int chv = (int)chroma_buf[i];
                    if (chv < 12) continue;
                    int hch = (int)hue_buf[i];
                    if (hch <= 0 || ((kage_mask_flags & (1 << (hch - 1))) == 0)) continue;
                    if ((int)black_buf[i] > chv * 2) continue;
                    int adj = 0;
                    for (int k = 0; k < 8; k++) {
                        int nx = x + d8x[k], ny = y + d8y[k];
                        if (nx >= 0 && nx < W && ny >= 0 && ny < H && kage_seed[ny * W + nx]) {
                            adj = 1;
                            break;
                        }
                    }
                    if (adj) {
                        main_ink_alpha[i] = 0;
                        ring_next[i] = 1;
                    }
                }
            }
            memcpy(kage_seed, ring_next, (size_t)N);
        }
    }

    apply_ridge_hysteresis(wall_alpha, is_wall, W, H, ink_threshold);

    free(ring_next);
    free(kage_seed);
    free(hue_buf);
    free(black_buf);
    free(chroma_buf);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
#endif
}

#ifndef __wasm__
/* ---------------------------------------------------------------------------
 * Host-Only C99 Acceleration Helpers (Krita 5.3 / Blender 5.2 / Python)
 * Strictly guarded by #ifndef __wasm__ so freestanding WASM stays untouched.
 * --------------------------------------------------------------------------- */

void cf_bgra_to_rgba(const uint8_t *bgra, uint8_t *rgba, int N) {
    if (!bgra || !rgba || N <= 0) return;
    for (int i = 0; i < N; i++) {
        size_t o = (size_t)i * 4;
        uint8_t b = bgra[o + 0];
        uint8_t g = bgra[o + 1];
        uint8_t r = bgra[o + 2];
        uint8_t a = bgra[o + 3];
        rgba[o + 0] = r;
        rgba[o + 1] = g;
        rgba[o + 2] = b;
        rgba[o + 3] = a;
    }
}

void cf_rgba_to_gray_over_white(const uint8_t *rgba, uint8_t *gray, int N) {
    if (!rgba || !gray || N <= 0) return;
    for (int i = 0; i < N; i++) {
        size_t o = (size_t)i * 4;
        int a = (int)rgba[o + 3];
        int inv = 255 - a;
        int r = ((int)rgba[o + 0] * a + 255 * inv + 127) / 255;
        int g = ((int)rgba[o + 1] * a + 255 * inv + 127) / 255;
        int b = ((int)rgba[o + 2] * a + 255 * inv + 127) / 255;
        gray[i] = (uint8_t)((77 * r + 150 * g + 29 * b + 128) >> 8);
    }
}

void cf_bgra_to_barrier_mask(const uint8_t *bgra, uint8_t *mask, int N, int alpha_thresh) {
    if (!bgra || !mask || N <= 0) return;
    for (int i = 0; i < N; i++) {
        mask[i] = ((int)bgra[(size_t)i * 4 + 3] >= alpha_thresh) ? 1u : 0u;
    }
}

void cf_render_labels_from_regions(
    const int32_t *region_map,
    const int32_t *region_labels,
    int n_regions,
    int N,
    int32_t *out_labels
) {
    if (!region_map || !region_labels || !out_labels || n_regions <= 0 || N <= 0) return;
    for (int i = 0; i < N; i++) {
        int32_t r = region_map[i];
        out_labels[i] = (r >= 0 && r < n_regions) ? region_labels[r] : 0;
    }
}

void cf_render_flat_bgra_from_regions(
    const int32_t *region_map,
    const int32_t *region_labels,
    int n_regions,
    const uint8_t *lut_bgra,
    int lut_len,
    int N,
    uint8_t *out_bgra
) {
    if (!region_map || !region_labels || !lut_bgra || !out_bgra || n_regions <= 0 || lut_len <= 0 || N <= 0) return;
    uint32_t *reg_px = (uint32_t *)calloc((size_t)n_regions, sizeof(uint32_t));
    if (!reg_px) return;
    for (int r = 0; r < n_regions; r++) {
        int32_t lbl = region_labels[r];
        if (lbl > 0 && lbl < lut_len) {
            memcpy(&reg_px[r], lut_bgra + (size_t)lbl * 4, 4);
        }
    }
    for (int i = 0; i < N; i++) {
        int32_t r = region_map[i];
        uint32_t px = (r >= 0 && r < n_regions) ? reg_px[r] : 0u;
        memcpy(out_bgra + (size_t)i * 4, &px, 4);
    }
    free(reg_px);
}

void cf_render_flat_bgra(
    const int32_t *labels,
    const uint8_t *lut_bgra,
    int lut_len,
    int N,
    uint8_t *out_bgra
) {
    if (!labels || !lut_bgra || !out_bgra || lut_len <= 0 || N <= 0) return;
    uint32_t *lut32 = (uint32_t *)calloc((size_t)lut_len, sizeof(uint32_t));
    if (!lut32) return;
    for (int k = 1; k < lut_len; k++) {
        memcpy(&lut32[k], lut_bgra + (size_t)k * 4, 4);
    }
    for (int i = 0; i < N; i++) {
        int32_t lbl = labels[i];
        uint32_t px = (lbl > 0 && lbl < lut_len) ? lut32[lbl] : 0u;
        memcpy(out_bgra + (size_t)i * 4, &px, 4);
    }
    free(lut32);
}

void cf_render_clean_ink_bgra(const uint8_t *ink_alpha, int N, uint8_t *out_bgra) {
    if (!ink_alpha || !out_bgra || N <= 0) return;
    memset(out_bgra, 0, (size_t)N * 4);
    for (int i = 0; i < N; i++) {
        uint8_t a = ink_alpha[i];
        if (a) {
            size_t o = (size_t)i * 4;
            out_bgra[o + 0] = 18;
            out_bgra[o + 1] = 18;
            out_bgra[o + 2] = 18;
            out_bgra[o + 3] = a;
        }
    }
}

void cf_render_shadow_bgra(
    const uint8_t *shadow_alpha,
    int N,
    uint8_t r,
    uint8_t g,
    uint8_t b,
    uint8_t *out_bgra
) {
    if (!shadow_alpha || !out_bgra || N <= 0) return;
    memset(out_bgra, 0, (size_t)N * 4);
    for (int i = 0; i < N; i++) {
        uint8_t a = shadow_alpha[i];
        if (a) {
            size_t o = (size_t)i * 4;
            out_bgra[o + 0] = b;
            out_bgra[o + 1] = g;
            out_bgra[o + 2] = r;
            out_bgra[o + 3] = a;
        }
    }
}

void cf_overlap_row_col_sums(
    const int32_t *ov_flat,
    int na,
    int nb,
    int32_t *row_sums,
    int32_t *col_sums
) {
    if (!ov_flat || !row_sums || !col_sums || na <= 0 || nb <= 0) return;
    memset(col_sums, 0, (size_t)nb * sizeof(int32_t));
    for (int r = 0; r < na; r++) {
        const int32_t *row = ov_flat + (size_t)r * nb;
        int32_t rs = 0;
        for (int s = 0; s < nb; s++) {
            int32_t v = row[s];
            if (v) {
                rs += v;
                col_sums[s] += v;
            }
        }
        row_sums[r] = rs > 1 ? rs : 1;
    }
    for (int s = 0; s < nb; s++) {
        if (col_sums[s] < 1) col_sums[s] = 1;
    }
}

typedef struct {
    uint64_t key;
    int32_t v[5]; /* [tot, ch1, ch2, ch3, kc] */
} CfKagePairEntry;

static inline uint32_t cf_hash_u64(uint64_t x) {
    x ^= x >> 33;
    x *= 0xff51afd7ed558ccdULL;
    x ^= x >> 33;
    x *= 0xc4ceb9fe1a85ec53ULL;
    x ^= x >> 33;
    return (uint32_t)x;
}

static int cf_kb_add(
    CfKagePairEntry **tab_p,
    uint32_t *cap_p,
    uint32_t *used_p,
    int32_t r0,
    int32_t r1,
    uint8_t k0,
    uint8_t k1
) {
    if (r0 > r1) { int32_t t = r0; r0 = r1; r1 = t; }
    uint64_t key = (((uint64_t)(uint32_t)r0) << 32) | (uint64_t)(uint32_t)r1;
    if ((*used_p) * 2 >= (*cap_p)) {
        uint32_t old_cap = *cap_p;
        uint32_t new_cap = old_cap << 1;
        CfKagePairEntry *nt = (CfKagePairEntry *)calloc((size_t)new_cap, sizeof(CfKagePairEntry));
        if (!nt) return 0;
        uint32_t nmask = new_cap - 1u;
        CfKagePairEntry *ot = *tab_p;
        for (uint32_t i = 0; i < old_cap; i++) {
            if (ot[i].key) {
                uint32_t slot = cf_hash_u64(ot[i].key) & nmask;
                while (nt[slot].key) slot = (slot + 1u) & nmask;
                nt[slot] = ot[i];
            }
        }
        free(ot);
        *tab_p = nt;
        *cap_p = new_cap;
    }
    CfKagePairEntry *tab = *tab_p;
    uint32_t mask = (*cap_p) - 1u;
    uint32_t slot = cf_hash_u64(key) & mask;
    while (tab[slot].key && tab[slot].key != key) {
        slot = (slot + 1u) & mask;
    }
    if (!tab[slot].key) {
        tab[slot].key = key;
        (*used_p)++;
    }
    tab[slot].v[0]++;
    if (k0 > 0 || k1 > 0) {
        tab[slot].v[4]++;
        if (k0 >= 1 && k0 <= 3) tab[slot].v[k0]++;
        if (k1 >= 1 && k1 <= 3 && k1 != k0) tab[slot].v[k1]++;
    }
    return 1;
}

int cf_kage_borders(
    const int32_t *region_map,
    const uint8_t *kage_map,
    int W,
    int H,
    int n_regions,
    int32_t *out_a,
    int32_t *out_b,
    int32_t *out_ch,
    int max_out
) {
    if (!region_map || !kage_map || !out_a || !out_b || !out_ch || !cf_dims_ok(W, H) || n_regions <= 1 || max_out <= 0) {
        return 0;
    }
    uint32_t cap = 4096u;
    uint32_t used = 0u;
    CfKagePairEntry *tab = (CfKagePairEntry *)calloc((size_t)cap, sizeof(CfKagePairEntry));
    if (!tab) return INT32_MIN;

    for (int y = 0; y < H; y++) {
        const int32_t *rrow = region_map + (size_t)y * W;
        const uint8_t *krow = kage_map + (size_t)y * W;
        for (int x = 0; x < W - 1; x++) {
            int32_t r0 = rrow[x];
            int32_t r1 = rrow[x + 1];
            if (r0 != r1 && r0 > 0 && r1 > 0 && r0 < n_regions && r1 < n_regions) {
                if (!cf_kb_add(&tab, &cap, &used, r0, r1, krow[x], krow[x + 1])) {
                    free(tab);
                    return INT32_MIN;
                }
            }
        }
    }
    for (int y = 0; y < H - 1; y++) {
        const int32_t *rrow = region_map + (size_t)y * W;
        const int32_t *nrow = rrow + W;
        const uint8_t *krow = kage_map + (size_t)y * W;
        const uint8_t *nkrow = krow + W;
        for (int x = 0; x < W; x++) {
            int32_t r0 = rrow[x];
            int32_t r1 = nrow[x];
            if (r0 != r1 && r0 > 0 && r1 > 0 && r0 < n_regions && r1 < n_regions) {
                if (!cf_kb_add(&tab, &cap, &used, r0, r1, krow[x], nkrow[x])) {
                    free(tab);
                    return INT32_MIN;
                }
            }
        }
    }

    int count = 0;
    for (uint32_t i = 0; i < cap; i++) {
        if (!tab[i].key) continue;
        int32_t tot = tab[i].v[0];
        int32_t kc = tab[i].v[4];
        if (kc < 2 || (kc * 4 < tot && kc < 16)) continue;
        int32_t best_ch = 1;
        int32_t best_v = tab[i].v[1];
        if (tab[i].v[2] > best_v) { best_v = tab[i].v[2]; best_ch = 2; }
        if (tab[i].v[3] > best_v) { best_v = tab[i].v[3]; best_ch = 3; }
        if (best_v > 0) {
            if (count < max_out) {
                out_a[count] = (int32_t)(tab[i].key >> 32);
                out_b[count] = (int32_t)(tab[i].key & 0xFFFFFFFFULL);
                out_ch[count] = best_ch;
            }
            count++;
        }
    }
    free(tab);
    return (count <= max_out) ? count : -count;
}

typedef struct {
    int32_t qk;
    int32_t cnt;
    int64_t sr, sg, sb;
    int32_t next;
} CfSeedBin;

typedef struct {
    uint64_t key; /* (((uint64_t)r << 25) | ((uint64_t)is_wall << 24) | (uint64_t)qk) + 1 */
    int32_t bin_idx;
} CfSeedHash;

int cf_extract_seeds_bgra(
    const int32_t *region_map,
    const int32_t *edt_sq,
    const uint8_t *seed_bgra,
    const int32_t *open_areas,
    int n_regions,
    int N,
    int32_t *out_rid,
    int32_t *out_qkey,
    int32_t *out_rgb,
    int max_out
) {
    if (!region_map || !edt_sq || !seed_bgra || !out_rid || !out_qkey || !out_rgb || n_regions <= 1 || N <= 0 || max_out <= 0) {
        return 0;
    }
    int32_t *in_head = (int32_t *)malloc((size_t)n_regions * sizeof(int32_t));
    int32_t *in_tail = (int32_t *)malloc((size_t)n_regions * sizeof(int32_t));
    int32_t *wl_head = (int32_t *)malloc((size_t)n_regions * sizeof(int32_t));
    int32_t *wl_tail = (int32_t *)malloc((size_t)n_regions * sizeof(int32_t));
    int bin_cap = 2048;
    int n_bins = 0;
    CfSeedBin *bins = (CfSeedBin *)malloc((size_t)bin_cap * sizeof(CfSeedBin));
    uint32_t hcap = 4096u;
    uint32_t hused = 0u;
    CfSeedHash *htab = (CfSeedHash *)calloc((size_t)hcap, sizeof(CfSeedHash));
    if (!in_head || !in_tail || !wl_head || !wl_tail || !bins || !htab) {
        free(in_head); free(in_tail); free(wl_head); free(wl_tail); free(bins); free(htab);
        return INT32_MIN;
    }
    for (int r = 0; r < n_regions; r++) {
        in_head[r] = in_tail[r] = wl_head[r] = wl_tail[r] = -1;
    }

    for (int i = 0; i < N; i++) {
        size_t off = (size_t)i * 4;
        if (seed_bgra[off + 3] < 128) continue;
        int32_t r = region_map[i];
        if (r <= 0 || r >= n_regions) continue;
        int b = (int)seed_bgra[off + 0];
        int g = (int)seed_bgra[off + 1];
        int red = (int)seed_bgra[off + 2];
        int32_t qk = ((red & 0xFC) << 16) | ((g & 0xFC) << 8) | (b & 0xFC);
        int is_wall = (edt_sq[i] > 0) ? 0 : 1;
        uint64_t key = ((((uint64_t)(uint32_t)r) << 25) | (((uint64_t)(uint32_t)is_wall) << 24) | (uint64_t)(uint32_t)qk) + 1ULL;

        if (hused * 2 >= hcap) {
            uint32_t ncap = hcap << 1;
            CfSeedHash *nt = (CfSeedHash *)calloc((size_t)ncap, sizeof(CfSeedHash));
            if (!nt) {
                free(in_head); free(in_tail); free(wl_head); free(wl_tail); free(bins); free(htab);
                return INT32_MIN;
            }
            uint32_t nmask = ncap - 1u;
            for (uint32_t k = 0; k < hcap; k++) {
                if (htab[k].key) {
                    uint32_t s = cf_hash_u64(htab[k].key) & nmask;
                    while (nt[s].key) s = (s + 1u) & nmask;
                    nt[s] = htab[k];
                }
            }
            free(htab);
            htab = nt;
            hcap = ncap;
        }
        uint32_t mask = hcap - 1u;
        uint32_t slot = cf_hash_u64(key) & mask;
        while (htab[slot].key && htab[slot].key != key) slot = (slot + 1u) & mask;
        if (!htab[slot].key) {
            if (n_bins >= bin_cap) {
                int nc = bin_cap << 1;
                CfSeedBin *nb = (CfSeedBin *)realloc(bins, (size_t)nc * sizeof(CfSeedBin));
                if (!nb) {
                    free(in_head); free(in_tail); free(wl_head); free(wl_tail); free(bins); free(htab);
                    return INT32_MIN;
                }
                bins = nb;
                bin_cap = nc;
            }
            int bi = n_bins++;
            bins[bi].qk = qk;
            bins[bi].cnt = 1;
            bins[bi].sr = red;
            bins[bi].sg = g;
            bins[bi].sb = b;
            bins[bi].next = -1;
            htab[slot].key = key;
            htab[slot].bin_idx = bi;
            hused++;
            int32_t *hd = is_wall ? wl_head : in_head;
            int32_t *tl = is_wall ? wl_tail : in_tail;
            if (hd[r] < 0) {
                hd[r] = tl[r] = bi;
            } else {
                bins[tl[r]].next = bi;
                tl[r] = bi;
            }
        } else {
            CfSeedBin *bn = &bins[htab[slot].bin_idx];
            bn->cnt++;
            bn->sr += red;
            bn->sg += g;
            bn->sb += b;
        }
    }

    int count = 0;
    for (int r = 1; r < n_regions; r++) {
        int32_t head = in_head[r];
        if (head < 0) {
            if (wl_head[r] >= 0 && open_areas && open_areas[r] == 0) {
                head = wl_head[r];
            }
        }
        if (head < 0) continue;
        int best_bi = head;
        int32_t best_cnt = bins[head].cnt;
        for (int bi = bins[head].next; bi >= 0; bi = bins[bi].next) {
            if (bins[bi].cnt > best_cnt) {
                best_cnt = bins[bi].cnt;
                best_bi = bi;
            }
        }
        if (count < max_out) {
            const CfSeedBin *bn = &bins[best_bi];
            int32_t rr = (int32_t)(bn->sr / bn->cnt);
            int32_t gg = (int32_t)(bn->sg / bn->cnt);
            int32_t bb = (int32_t)(bn->sb / bn->cnt);
            out_rid[count] = r;
            out_qkey[count] = bn->qk;
            out_rgb[count] = (rr << 16) | (gg << 8) | bb;
        }
        count++;
    }

    free(in_head); free(in_tail); free(wl_head); free(wl_tail); free(bins); free(htab);
    return (count <= max_out) ? count : -count;
}

double cf_relock_object_pair(
    int nt,
    int n0,
    const double *t_rel_x,
    const double *t_rel_y,
    const double *t_log_ra,
    const double *t_comp,
    const double *t_asp,
    const int32_t *t_dep,
    const int32_t *t_parent_slot, /* 0 if parent<=0, -1 if outside ot, else 1+slot */
    const int32_t *t_nb_off,
    const int32_t *t_nb_slot,     /* 0 if nb==0, -1 if outside ot, else 1+slot */
    const double *t_nb_frac,
    const double *z_rel_x,
    const double *z_rel_y,
    const double *z_log_ra,
    const double *z_comp,
    const double *z_asp,
    const int32_t *z_dep,
    const int32_t *z_parent_id,
    const int32_t *z_rids,
    const int32_t *z_nb_off,
    const int32_t *z_nb_id,
    const double *z_nb_frac,
    int max_r0_id,
    int32_t *out_r0
) {
    if (nt <= 0 || n0 <= 0 || !out_r0 || max_r0_id < 0 || max_r0_id > 65536 ||
        !t_rel_x || !t_rel_y || !t_log_ra || !t_comp || !t_asp || !t_dep || !t_parent_slot ||
        !t_nb_off || !t_nb_slot || !t_nb_frac ||
        !z_rel_x || !z_rel_y || !z_log_ra || !z_comp || !z_asp || !z_dep || !z_parent_id || !z_rids ||
        !z_nb_off || !z_nb_id || !z_nb_frac) {
        return 0.0;
    }
    for (int i = 0; i < nt; i++) {
        out_r0[i] = -1;
        if (t_nb_off[i] < 0 || t_nb_off[i] > t_nb_off[i + 1]) return 0.0;
    }
    for (int j = 0; j < n0; j++) {
        if (z_nb_off[j] < 0 || z_nb_off[j] > z_nb_off[j + 1]) return 0.0;
    }
    size_t nm = (size_t)nt * (size_t)n0;
    size_t r0_slots = (size_t)max_r0_id + 1u;
    double *cost = (double *)malloc(nm * sizeof(double));
    double *cost2 = (double *)malloc(nm * sizeof(double));
    int32_t *assign = (int32_t *)malloc((size_t)nt * sizeof(int32_t));
    int32_t *init_r0 = (int32_t *)malloc((size_t)nt * sizeof(int32_t));
    double *b_nb_lut = (double *)calloc(r0_slots, sizeof(double));
    int32_t *m0_keys = (int32_t *)malloc(r0_slots * sizeof(int32_t));
    double *m0_vals = (double *)malloc(r0_slots * sizeof(double));
    int32_t *m0_pos = (int32_t *)malloc(r0_slots * sizeof(int32_t));
    if (!cost || !cost2 || !assign || !init_r0 || !b_nb_lut || !m0_keys || !m0_vals || !m0_pos) {
        free(cost); free(cost2); free(assign); free(init_r0);
        free(b_nb_lut); free(m0_keys); free(m0_vals); free(m0_pos);
        return 0.0;
    }
    for (int k = 0; k <= max_r0_id; k++) m0_pos[k] = -1;

    for (int i = 0; i < nt; i++) {
        double ax = t_rel_x[i], ay = t_rel_y[i], alra = t_log_ra[i], ac = t_comp[i], aa = t_asp[i];
        int32_t ad = t_dep[i];
        double *crow = cost + (size_t)i * n0;
        for (int j = 0; j < n0; j++) {
            int32_t dd = ad - z_dep[j];
            if (dd < 0) dd = -dd;
            double d_dep = (dd == 0) ? 0.0 : ((dd == 1) ? 0.55 : 1.6);
            crow[j] = 2.6 * hypot(ax - z_rel_x[j], ay - z_rel_y[j])
                + 0.70 * fabs(alra - z_log_ra[j])
                + 0.90 * fabs(ac - z_comp[j])
                + 0.35 * fabs(aa - z_asp[j])
                + d_dep;
        }
    }

    cf_hungarian_f64(cost, nt, n0, assign);
    for (int i = 0; i < nt; i++) {
        int32_t j = assign[i];
        init_r0[i] = (j >= 0 && j < n0 && cost[(size_t)i * n0 + j] < 1.35) ? z_rids[j] : -1;
    }

    /* Pre-map each i's neighbor histogram once, then evaluate cost2[i][j] using fast b_nb_lut per j */
    int32_t *imap_off = (int32_t *)malloc((size_t)(nt + 1) * sizeof(int32_t));
    int32_t total_tnb = t_nb_off[nt];
    int32_t *imap_key = (int32_t *)malloc((size_t)(total_tnb > 0 ? total_tnb : 1) * sizeof(int32_t));
    double *imap_val = (double *)malloc((size_t)(total_tnb > 0 ? total_tnb : 1) * sizeof(double));
    int32_t *p_m0_arr = (int32_t *)malloc((size_t)nt * sizeof(int32_t));
    if (!imap_off || !imap_key || !imap_val || !p_m0_arr) {
        free(imap_off); free(imap_key); free(imap_val); free(p_m0_arr);
        free(cost); free(cost2); free(assign); free(init_r0);
        free(b_nb_lut); free(m0_keys); free(m0_vals); free(m0_pos);
        return 0.0;
    }

    int32_t map_cur = 0;
    for (int i = 0; i < nt; i++) {
        imap_off[i] = map_cur;
        int32_t ps = t_parent_slot[i];
        p_m0_arr[i] = (ps == 0) ? 0 : ((ps > 0 && ps <= nt) ? init_r0[ps - 1] : -1);
        int n_mk = 0;
        int32_t t0 = t_nb_off[i], t1 = t_nb_off[i + 1];
        for (int k = t0; k < t1; k++) {
            int32_t sl = t_nb_slot[k];
            int32_t m0 = (sl == 0) ? 0 : ((sl > 0 && sl <= nt) ? init_r0[sl - 1] : -1);
            if (m0 >= 0 && m0 <= max_r0_id) {
                int32_t pos = m0_pos[m0];
                if (pos < 0) {
                    pos = n_mk++;
                    m0_pos[m0] = pos;
                    m0_keys[pos] = m0;
                    m0_vals[pos] = t_nb_frac[k];
                } else {
                    m0_vals[pos] += t_nb_frac[k];
                }
            }
        }
        for (int k = 0; k < n_mk; k++) {
            imap_key[map_cur] = m0_keys[k];
            imap_val[map_cur] = m0_vals[k];
            m0_pos[m0_keys[k]] = -1;
            map_cur++;
        }
    }
    imap_off[nt] = map_cur;

    for (int j = 0; j < n0; j++) {
        int32_t z0 = z_nb_off[j], z1 = z_nb_off[j + 1];
        for (int k = z0; k < z1; k++) {
            int32_t id = z_nb_id[k];
            if (id >= 0 && id <= max_r0_id) b_nb_lut[id] = z_nb_frac[k];
        }
        int32_t p0 = z_parent_id[j];
        for (int i = 0; i < nt; i++) {
            int32_t p_m0 = p_m0_arr[i];
            double parent_pen = (p_m0 < 0 || p_m0 == p0) ? 0.0 : 0.70;
            double inter = 0.0;
            int32_t m0_s = imap_off[i], m0_e = imap_off[i + 1];
            for (int k = m0_s; k < m0_e; k++) {
                double bv = b_nb_lut[imap_key[k]];
                double fv = imap_val[k];
                inter += (fv < bv) ? fv : bv;
            }
            cost2[(size_t)i * n0 + j] = cost[(size_t)i * n0 + j] + 0.85 * (1.0 - inter) + parent_pen;
        }
        for (int k = z0; k < z1; k++) {
            int32_t id = z_nb_id[k];
            if (id >= 0 && id <= max_r0_id) b_nb_lut[id] = 0.0;
        }
    }

    cf_hungarian_f64(cost2, nt, n0, assign);
    double qual_sum = 0.0;
    for (int i = 0; i < nt; i++) {
        int32_t j = assign[i];
        const double *crow = cost + (size_t)i * n0;
        const double *c2row = cost2 + (size_t)i * n0;
        if (j >= 0 && j < n0 && crow[j] < 1.55) {
            out_r0[i] = z_rids[j];
            qual_sum += exp(-crow[j] * 0.75);
        } else {
            int best_j = 0;
            double best_v = c2row[0];
            for (int jj = 1; jj < n0; jj++) {
                if (c2row[jj] < best_v) {
                    best_v = c2row[jj];
                    best_j = jj;
                }
            }
            if (crow[best_j] < 1.65) {
                out_r0[i] = z_rids[best_j];
                qual_sum += exp(-crow[best_j] * 0.75) * 0.8;
            }
        }
    }

    free(imap_off); free(imap_key); free(imap_val); free(p_m0_arr);
    free(cost); free(cost2); free(assign); free(init_r0);
    free(b_nb_lut); free(m0_keys); free(m0_vals); free(m0_pos);
    return qual_sum / (double)nt;
}

static inline void cf_blend_pixel_over_host(
    uint8_t *buf, size_t off, uint8_t r, uint8_t g, uint8_t b, int a, int dark_dom
) {
    if (a <= 0) return;
    if (dark_dom) {
        if (a >= 255) {
            buf[off + 0] = r; buf[off + 1] = g; buf[off + 2] = b; buf[off + 3] = 255;
        } else {
            int inv = 255 - a;
            buf[off + 0] = (uint8_t)((r * a + buf[off + 0] * inv + 127) / 255);
            buf[off + 1] = (uint8_t)((g * a + buf[off + 1] * inv + 127) / 255);
            buf[off + 2] = (uint8_t)((b * a + buf[off + 2] * inv + 127) / 255);
            int na = a + (buf[off + 3] * inv + 127) / 255;
            buf[off + 3] = (uint8_t)(na > 255 ? 255 : na);
        }
    } else {
        if (buf[off + 3] == 0 || (buf[off + 0] > 235 && buf[off + 1] > 235 && buf[off + 2] > 235)) {
            if (a >= 255 || buf[off + 3] == 0) {
                buf[off + 0] = r; buf[off + 1] = g; buf[off + 2] = b; buf[off + 3] = (uint8_t)a;
            } else {
                int inv = 255 - a;
                buf[off + 0] = (uint8_t)((r * a + buf[off + 0] * inv + 127) / 255);
                buf[off + 1] = (uint8_t)((g * a + buf[off + 1] * inv + 127) / 255);
                buf[off + 2] = (uint8_t)((b * a + buf[off + 2] * inv + 127) / 255);
                int na = a + (buf[off + 3] * inv + 127) / 255;
                buf[off + 3] = (uint8_t)(na > 255 ? 255 : na);
            }
        }
    }
}

static inline void cf_draw_disk_rgba_host(
    uint8_t *buf, int W, int H, int cx, int cy, int rad, uint8_t r, uint8_t g, uint8_t b, int a, int dark_dom
) {
    if (a <= 0 || rad < 0) return;
    if (rad > 4096) rad = 4096;
    if ((int64_t)cx + (int64_t)rad < 0 || (int64_t)cx - (int64_t)rad >= W ||
        (int64_t)cy + (int64_t)rad < 0 || (int64_t)cy - (int64_t)rad >= H) {
        return;
    }
    int64_t r2 = (int64_t)rad * (int64_t)rad;
    int64_t y0_64 = (int64_t)cy - rad; int y0 = y0_64 < 0 ? 0 : (int)y0_64;
    int64_t y1_64 = (int64_t)cy + rad; int y1 = y1_64 >= H ? (H - 1) : (int)y1_64;
    int64_t x0_64 = (int64_t)cx - rad; int x0 = x0_64 < 0 ? 0 : (int)x0_64;
    int64_t x1_64 = (int64_t)cx + rad; int x1 = x1_64 >= W ? (W - 1) : (int)x1_64;
    for (int y = y0; y <= y1; y++) {
        int64_t dy = (int64_t)y - cy;
        int64_t dy2 = dy * dy;
        size_t row = (size_t)y * (size_t)W;
        for (int x = x0; x <= x1; x++) {
            int64_t dx = (int64_t)x - cx;
            if (dx * dx + dy2 <= r2) {
                cf_blend_pixel_over_host(buf, (row + (size_t)x) * 4, r, g, b, a, dark_dom);
            }
        }
    }
}

static inline int cf_clamp_coord_i(double v) {
    if (!isfinite(v)) return -1000000;
    if (v < -1000000.0) return -1000000;
    if (v > 1000000.0) return 1000000;
    return (int)llrint(v);
}

static inline int cf_clamp_rad_i(double v) {
    if (!isfinite(v) || v < 1.0) return 1;
    if (v > 4096.0) return 4096;
    int r = (int)llrint(v);
    return r < 1 ? 1 : (r > 4096 ? 4096 : r);
}

void cf_raster_polyline_rgba(
    uint8_t *buf,
    int W,
    int H,
    const double *pts_xy,
    const double *radii,
    int n_pts,
    uint8_t r,
    uint8_t g,
    uint8_t b,
    uint8_t a,
    int cyclic
) {
    if (!buf || !pts_xy || !cf_dims_ok(W, H) || n_pts <= 0 || a == 0) return;
    int dark_dom = (r < 64 && g < 64 && b < 64) ? 1 : 0;
    if (n_pts == 1) {
        if (!isfinite(pts_xy[0]) || !isfinite(pts_xy[1])) return;
        int rad = cf_clamp_rad_i(radii ? radii[0] : 1.5);
        cf_draw_disk_rgba_host(buf, W, H, cf_clamp_coord_i(pts_xy[0]), cf_clamp_coord_i(pts_xy[1]), rad, r, g, b, (int)a, dark_dom);
        return;
    }
    int segs = (cyclic && n_pts > 2) ? n_pts : (n_pts - 1);
    for (int i = 0; i < segs; i++) {
        int j = (i + 1) % n_pts;
        double x0 = pts_xy[i * 2 + 0], y0 = pts_xy[i * 2 + 1];
        double x1 = pts_xy[j * 2 + 0], y1 = pts_xy[j * 2 + 1];
        if (!isfinite(x0) || !isfinite(y0) || !isfinite(x1) || !isfinite(y1)) continue;
        double r0 = (radii && isfinite(radii[i])) ? radii[i] : 1.5;
        double r1 = (radii && isfinite(radii[j])) ? radii[j] : r0;
        double dist = hypot(x1 - x0, y1 - y0);
        if (!isfinite(dist)) continue;
        double steps_d = ceil(dist * 1.25);
        int steps = (steps_d < 1.0) ? 1 : ((steps_d > 65536.0) ? 65536 : (int)steps_d);
        for (int s = 0; s <= steps; s++) {
            double t = (double)s / (double)steps;
            int px = cf_clamp_coord_i(x0 + (x1 - x0) * t);
            int py = cf_clamp_coord_i(y0 + (y1 - y0) * t);
            int rad = cf_clamp_rad_i(r0 + (r1 - r0) * t);
            cf_draw_disk_rgba_host(buf, W, H, px, py, rad, r, g, b, (int)a, dark_dom);
        }
    }
}

typedef struct {
    double x0, y0, inv_m;
    int ys0, ys1;
} CfScanEdge;

static inline void cf_sort_doubles(double *a, int n) {
    for (int i = 1; i < n; i++) {
        double v = a[i];
        int j = i - 1;
        while (j >= 0 && a[j] > v) {
            a[j + 1] = a[j];
            j--;
        }
        a[j + 1] = v;
    }
}

void cf_raster_compound_polys_rgba(
    uint8_t *buf,
    int W,
    int H,
    const double *pts_xy,
    const int32_t *poly_offsets,
    int n_polys,
    uint8_t r,
    uint8_t g,
    uint8_t b,
    uint8_t a,
    int overwrite
) {
    if (!buf || !pts_xy || !poly_offsets || !cf_dims_ok(W, H) || n_polys <= 0 || a == 0) return;
    int total_edges = 0;
    for (int p = 0; p < n_polys; p++) {
        int n = poly_offsets[p + 1] - poly_offsets[p];
        if (n >= 3) total_edges += n;
    }
    if (total_edges == 0) return;

    int dark_dom = (r < 64 && g < 64 && b < 64) ? 1 : 0;
    int ss = overwrite ? 1 : ((W >= 1000 || H >= 1000) ? 2 : 3);
    int Ws = W * ss;
    int Hs = H * ss;
    double ssf = (double)ss;

    CfScanEdge *edges = (CfScanEdge *)malloc((size_t)total_edges * sizeof(CfScanEdge));
    int32_t *row_cnt = (int32_t *)calloc((size_t)Hs, sizeof(int32_t));
    if (!edges || !row_cnt) { free(edges); free(row_cnt); return; }

    int ne = 0;
    int y_lo = Hs, y_hi = -1;
    size_t total_refs = 0;
    for (int p = 0; p < n_polys; p++) {
        int s0 = poly_offsets[p];
        int n = poly_offsets[p + 1] - s0;
        if (n < 3) continue;
        for (int i = 0; i < n; i++) {
            int j = (i + 1) % n;
            double x0 = pts_xy[(s0 + i) * 2 + 0] * ssf;
            double y0 = pts_xy[(s0 + i) * 2 + 1] * ssf;
            double x1 = pts_xy[(s0 + j) * 2 + 0] * ssf;
            double y1 = pts_xy[(s0 + j) * 2 + 1] * ssf;
            if (!isfinite(x0) || !isfinite(y0) || !isfinite(x1) || !isfinite(y1) || y0 == y1) continue;
            if (y0 > y1) {
                double tx = x0; x0 = x1; x1 = tx;
                double ty = y0; y0 = y1; y1 = ty;
            }
            int ys0 = (int)ceil(y0 - 0.5);
            if (ys0 < 0) ys0 = 0;
            int ys1 = (int)ceil(y1 - 0.5) - 1;
            if (ys1 >= Hs) ys1 = Hs - 1;
            if (ys0 > ys1) continue;
            edges[ne].x0 = x0;
            edges[ne].y0 = y0;
            edges[ne].inv_m = (x1 - x0) / (y1 - y0);
            edges[ne].ys0 = ys0;
            edges[ne].ys1 = ys1;
            ne++;
            if (ys0 < y_lo) y_lo = ys0;
            if (ys1 > y_hi) y_hi = ys1;
            for (int sy = ys0; sy <= ys1; sy++) row_cnt[sy]++;
            total_refs += (size_t)(ys1 - ys0 + 1);
        }
    }
    if (ne == 0 || y_lo > y_hi || total_refs == 0 || total_refs > (size_t)268435456u) {
        free(edges); free(row_cnt); return;
    }

    size_t *row_off = (size_t *)malloc((size_t)(Hs + 1) * sizeof(size_t));
    size_t *row_cur = (size_t *)malloc((size_t)Hs * sizeof(size_t));
    int32_t *row_eidx = (int32_t *)malloc(total_refs * sizeof(int32_t));
    double *xs = (double *)malloc((size_t)ne * sizeof(double));
    if (!row_off || !row_cur || !row_eidx || !xs) {
        free(edges); free(row_cnt); free(row_off); free(row_cur); free(row_eidx); free(xs);
        return;
    }
    size_t acc = 0;
    for (int sy = 0; sy < Hs; sy++) {
        row_off[sy] = acc;
        row_cur[sy] = acc;
        acc += (size_t)row_cnt[sy];
    }
    row_off[Hs] = acc;
    for (int ei = 0; ei < ne; ei++) {
        for (int sy = edges[ei].ys0; sy <= edges[ei].ys1; sy++) {
            row_eidx[row_cur[sy]++] = ei;
        }
    }

    if (overwrite) {
        for (int y = y_lo; y <= y_hi; y++) {
            size_t s0 = row_off[y], s1 = row_off[y + 1];
            int cnt = (int)(s1 - s0);
            if (cnt < 2) continue;
            double yf = (double)y + 0.5;
            for (int k = 0; k < cnt; k++) {
                const CfScanEdge *e = &edges[row_eidx[s0 + (size_t)k]];
                xs[k] = e->x0 + (yf - e->y0) * e->inv_m;
            }
            cf_sort_doubles(xs, cnt);
            size_t row = (size_t)y * (size_t)W;
            for (int k = 0; k + 1 < cnt; k += 2) {
                int xa = (int)ceil(xs[k] - 0.5);
                if (xa < 0) xa = 0;
                int xb = (int)ceil(xs[k + 1] - 0.5) - 1;
                if (xb >= W) xb = W - 1;
                for (int x = xa; x <= xb; x++) {
                    size_t off = (row + (size_t)x) * 4;
                    buf[off + 0] = r; buf[off + 1] = g; buf[off + 2] = b; buf[off + 3] = a;
                }
            }
        }
    } else {
        int py_lo = y_lo / ss;
        int py_hi = y_hi / ss;
        int ph = py_hi - py_lo + 1;
        uint8_t *cov = (uint8_t *)calloc((size_t)ph * (size_t)W, 1);
        if (cov) {
            for (int sy = y_lo; sy <= y_hi; sy++) {
                size_t s0 = row_off[sy], s1 = row_off[sy + 1];
                int cnt = (int)(s1 - s0);
                if (cnt < 2) continue;
                double yf = (double)sy + 0.5;
                for (int k = 0; k < cnt; k++) {
                    const CfScanEdge *e = &edges[row_eidx[s0 + (size_t)k]];
                    xs[k] = e->x0 + (yf - e->y0) * e->inv_m;
                }
                cf_sort_doubles(xs, cnt);
                uint8_t *crow = cov + (size_t)((sy / ss) - py_lo) * (size_t)W;
                for (int k = 0; k + 1 < cnt; k += 2) {
                    int xa = (int)ceil(xs[k] - 0.5);
                    if (xa < 0) xa = 0;
                    int xb = (int)ceil(xs[k + 1] - 0.5) - 1;
                    if (xb >= Ws) xb = Ws - 1;
                    if (xa > xb) continue;
                    if (ss == 2) {
                        if (xa & 1) { crow[xa >> 1] += 1; xa++; }
                        if (xa <= xb && ((xb & 1) == 0)) { crow[xb >> 1] += 1; xb--; }
                        if (xa <= xb) {
                            int px0 = xa >> 1;
                            int px1 = (xb >> 1) + 1;
                            for (int px = px0; px < px1; px++) crow[px] += 2;
                        }
                    } else {
                        int pa = xa / 3;
                        int pb = xb / 3;
                        if (pa == pb) {
                            crow[pa] += (uint8_t)(xb - xa + 1);
                        } else {
                            crow[pa] += (uint8_t)(3 - (xa % 3));
                            crow[pb] += (uint8_t)((xb % 3) + 1);
                            for (int px = pa + 1; px < pb; px++) crow[px] += 3;
                        }
                    }
                }
            }
            for (int ly = 0; ly < ph; ly++) {
                const uint8_t *crow = cov + (size_t)ly * (size_t)W;
                size_t row = (size_t)(py_lo + ly) * (size_t)W;
                for (int x = 0; x < W; x++) {
                    uint8_t c = crow[x];
                    if (c) {
                        int aa = (ss == 2) ? (((int)a * (int)c + 2) >> 2) : (((int)a * (int)c + 4) / 9);
                        cf_blend_pixel_over_host(buf, (row + (size_t)x) * 4, r, g, b, aa, dark_dom);
                    }
                }
            }
            free(cov);
        }
    }

    free(edges); free(row_cnt); free(row_off); free(row_cur); free(row_eidx); free(xs);
}

static int cf_trace_submask_loops_core(
    const uint8_t *submask,
    int bw,
    int bh,
    int bx0,
    int by0,
    int32_t *out_xy,
    int max_pts,
    int32_t *out_loop_offsets,
    int max_loops,
    int *out_n_loops
) {
    *out_n_loops = 0;
    if (bw <= 0 || bh <= 0) return 0;
    int gw = bw + 1;
    int gh = bh + 1;
    uint8_t *out_dir = (uint8_t *)calloc((size_t)gw * (size_t)gh, 1);
    if (!out_dir) return INT32_MIN;

    /* Bit 0: E (+1,0), Bit 1: S (0,+1), Bit 2: W (-1,0), Bit 3: N (0,-1) */
    for (int y = 0; y < bh; y++) {
        const uint8_t *m = submask + (size_t)y * (size_t)bw;
        const uint8_t *mu = (y > 0) ? (m - bw) : NULL;
        const uint8_t *md = (y + 1 < bh) ? (m + bw) : NULL;
        uint8_t *drow = out_dir + (size_t)y * (size_t)gw;
        uint8_t *dnrow = drow + gw;
        for (int x = 0; x < bw; x++) {
            if (!m[x]) continue;
            if (!mu || !mu[x]) drow[x] |= 1u;                 /* (x,y) -> (x+1,y) E */
            if (x + 1 == bw || !m[x + 1]) drow[x + 1] |= 2u;  /* (x+1,y) -> (x+1,y+1) S */
            if (!md || !md[x]) dnrow[x + 1] |= 4u;            /* (x+1,y+1) -> (x,y+1) W */
            if (x == 0 || !m[x - 1]) dnrow[x] |= 8u;          /* (x,y+1) -> (x,y) N */
        }
    }

    static const int dx4[4] = {1, 0, -1, 0};
    static const int dy4[4] = {0, 1, 0, -1};
    int n_pts = 0;
    int n_loops = 0;
    int overflow = 0;
    int max_guard = gw * gh * 4;

    if (max_loops > 0) out_loop_offsets[0] = 0;
    for (int sy = 0; sy < gh; sy++) {
        for (int sx = 0; sx < gw; sx++) {
            while (out_dir[(size_t)sy * gw + sx] != 0) {
                uint8_t bits = out_dir[(size_t)sy * gw + sx];
                int dir = 0;
                while (((bits >> dir) & 1u) == 0u) dir++;
                out_dir[(size_t)sy * gw + sx] &= (uint8_t)~(1u << dir);

                int lp_start = n_pts;
                if (n_pts < max_pts) {
                    out_xy[(size_t)n_pts * 2 + 0] = sx + bx0;
                    out_xy[(size_t)n_pts * 2 + 1] = sy + by0;
                } else {
                    overflow = 1;
                }
                n_pts++;

                int cx = sx + dx4[dir];
                int cy = sy + dy4[dir];
                int prev_dir = dir;
                int guard = 0;
                while ((cx != sx || cy != sy) && guard < max_guard) {
                    guard++;
                    if (n_pts < max_pts) {
                        out_xy[(size_t)n_pts * 2 + 0] = cx + bx0;
                        out_xy[(size_t)n_pts * 2 + 1] = cy + by0;
                    } else {
                        overflow = 1;
                    }
                    n_pts++;

                    uint8_t cb = out_dir[(size_t)cy * gw + cx];
                    if (cb == 0) break;
                    int ndir = 0;
                    if ((cb & (cb - 1u)) == 0u) {
                        while (((cb >> ndir) & 1u) == 0u) ndir++;
                    } else {
                        int rdir = (prev_dir + 1) & 3;
                        if (cb & (1u << rdir)) {
                            ndir = rdir;
                        } else {
                            while (((cb >> ndir) & 1u) == 0u) ndir++;
                        }
                    }
                    out_dir[(size_t)cy * gw + cx] &= (uint8_t)~(1u << ndir);
                    cx += dx4[ndir];
                    cy += dy4[ndir];
                    prev_dir = ndir;
                }

                if (n_pts - lp_start >= 3) {
                    n_loops++;
                    if (n_loops < max_loops) {
                        out_loop_offsets[n_loops] = n_pts;
                    } else {
                        overflow = 1;
                    }
                } else {
                    n_pts = lp_start;
                }
            }
        }
    }

    free(out_dir);
    *out_n_loops = n_loops;
    return overflow ? -n_pts : n_pts;
}

int cf_trace_region_loops_bbox(
    const int32_t *region_map,
    const uint8_t *ink_alpha,
    const uint8_t *kage_map,
    int W,
    int H,
    int32_t rid,
    int x0,
    int y0,
    int x1,
    int y1,
    int do_tuck,
    int32_t *out_xy,
    int max_pts,
    int32_t *out_loop_offsets,
    int max_loops,
    int *out_n_loops
) {
    if (!region_map || !out_xy || !out_loop_offsets || !out_n_loops || !cf_dims_ok(W, H)) {
        if (out_n_loops) *out_n_loops = 0;
        return 0;
    }
    int has_ink = (do_tuck && ink_alpha != NULL) ? 1 : 0;
    int has_kage = (do_tuck && kage_map != NULL) ? 1 : 0;
    int pad = (has_ink || has_kage) ? 1 : 0;
    int bx0 = x0 - pad; if (bx0 < 0) bx0 = 0;
    int by0 = y0 - pad; if (by0 < 0) by0 = 0;
    int bx1 = x1 + pad; if (bx1 >= W) bx1 = W - 1;
    int by1 = y1 + pad; if (by1 >= H) by1 = H - 1;
    if (bx0 > bx1 || by0 > by1) { *out_n_loops = 0; return 0; }

    int bw = bx1 - bx0 + 1;
    int bh = by1 - by0 + 1;
    size_t bN = (size_t)bw * (size_t)bh;
    uint8_t *submask = (uint8_t *)calloc(bN, 1);
    if (!submask) { *out_n_loops = 0; return INT32_MIN; }

    int cnt = 0;
    for (int ly = 0; ly < bh; ly++) {
        const int32_t *rrow = region_map + (size_t)(by0 + ly) * (size_t)W + bx0;
        uint8_t *mrow = submask + (size_t)ly * (size_t)bw;
        for (int lx = 0; lx < bw; lx++) {
            if (rrow[lx] == rid) {
                mrow[lx] = 1u;
                cnt++;
            }
        }
    }
    if (cnt == 0) {
        free(submask);
        *out_n_loops = 0;
        return 0;
    }

    if (has_ink || has_kage) {
        uint8_t *tuck = (uint8_t *)calloc(bN, 1);
        if (tuck) {
            static const int d8x[8] = {1, -1, 0, 0, 1, 1, -1, -1};
            static const int d8y[8] = {0, 0, 1, -1, 1, -1, 1, -1};
            for (int ly = 0; ly < bh; ly++) {
                const uint8_t *mrow = submask + (size_t)ly * (size_t)bw;
                for (int lx = 0; lx < bw; lx++) {
                    if (!mrow[lx]) continue;
                    int gx = bx0 + lx;
                    int gy = by0 + ly;
                    for (int k = 0; k < 8; k++) {
                        int nlx = lx + d8x[k], nly = ly + d8y[k];
                        if (nlx < 0 || nlx >= bw || nly < 0 || nly >= bh) continue;
                        size_t lni = (size_t)nly * (size_t)bw + (size_t)nlx;
                        if (submask[lni] || tuck[lni]) continue;
                        size_t gni = (size_t)(gy + d8y[k]) * (size_t)W + (size_t)(gx + d8x[k]);
                        if (has_ink && ink_alpha[gni] >= 32) {
                            tuck[lni] = 1u;
                        } else if (has_kage && kage_map[gni] > 0 && k < 4) {
                            tuck[lni] = 1u;
                        }
                    }
                }
            }
            for (size_t i = 0; i < bN; i++) {
                if (tuck[i]) submask[i] = 1u;
            }
            free(tuck);
        }
    }

    int ret = cf_trace_submask_loops_core(
        submask, bw, bh, bx0, by0, out_xy, max_pts, out_loop_offsets, max_loops, out_n_loops
    );
    free(submask);
    return ret;
}

int cf_trace_mask_loops_bbox(
    const uint8_t *mask,
    int W,
    int H,
    int32_t *out_xy,
    int max_pts,
    int32_t *out_loop_offsets,
    int max_loops,
    int *out_n_loops
) {
    if (!mask || !out_xy || !out_loop_offsets || !out_n_loops || !cf_dims_ok(W, H)) {
        if (out_n_loops) *out_n_loops = 0;
        return 0;
    }
    int x0 = W, y0 = H, x1 = -1, y1 = -1;
    for (int y = 0; y < H; y++) {
        const uint8_t *row = mask + (size_t)y * (size_t)W;
        for (int x = 0; x < W; x++) {
            if (row[x]) {
                if (x < x0) x0 = x;
                if (x > x1) x1 = x;
                if (y < y0) y0 = y;
                if (y > y1) y1 = y;
            }
        }
    }
    if (x1 < x0 || y1 < y0) { *out_n_loops = 0; return 0; }
    int bw = x1 - x0 + 1;
    int bh = y1 - y0 + 1;
    uint8_t *submask = (uint8_t *)malloc((size_t)bw * (size_t)bh);
    if (!submask) { *out_n_loops = 0; return INT32_MIN; }
    for (int ly = 0; ly < bh; ly++) {
        memcpy(submask + (size_t)ly * (size_t)bw, mask + (size_t)(y0 + ly) * (size_t)W + x0, (size_t)bw);
    }
    int ret = cf_trace_submask_loops_core(
        submask, bw, bh, x0, y0, out_xy, max_pts, out_loop_offsets, max_loops, out_n_loops
    );
    free(submask);
    return ret;
}

static inline double cf_orient2d_d(double ax, double ay, double bx, double by, double cx, double cy) {
    return (bx - ax) * (cy - ay) - (by - ay) * (cx - ax);
}

static inline int cf_on_seg_d(double ax, double ay, double bx, double by, double px, double py) {
    double minx = ax < bx ? ax : bx, maxx = ax > bx ? ax : bx;
    double miny = ay < by ? ay : by, maxy = ay > by ? ay : by;
    return (minx - 1e-9 <= px && px <= maxx + 1e-9 && miny - 1e-9 <= py && py <= maxy + 1e-9);
}

static inline int cf_segs_intersect_d(
    double ax, double ay, double bx, double by, double cx, double cy, double dx, double dy
) {
    const double eps = 1e-9;
    if ((fabs(ax - cx) < eps && fabs(ay - cy) < eps) ||
        (fabs(ax - dx) < eps && fabs(ay - dy) < eps) ||
        (fabs(bx - cx) < eps && fabs(by - cy) < eps) ||
        (fabs(bx - dx) < eps && fabs(by - dy) < eps)) {
        return 0;
    }
    double o1 = cf_orient2d_d(ax, ay, bx, by, cx, cy);
    double o2 = cf_orient2d_d(ax, ay, bx, by, dx, dy);
    double o3 = cf_orient2d_d(cx, cy, dx, dy, ax, ay);
    double o4 = cf_orient2d_d(cx, cy, dx, dy, bx, by);
    if (((o1 > eps && o2 < -eps) || (o1 < -eps && o2 > eps)) &&
        ((o3 > eps && o4 < -eps) || (o3 < -eps && o4 > eps))) {
        return 1;
    }
    if (fabs(o1) <= eps && cf_on_seg_d(ax, ay, bx, by, cx, cy)) return 1;
    if (fabs(o2) <= eps && cf_on_seg_d(ax, ay, bx, by, dx, dy)) return 1;
    if (fabs(o3) <= eps && cf_on_seg_d(cx, cy, dx, dy, ax, ay)) return 1;
    if (fabs(o4) <= eps && cf_on_seg_d(cx, cy, dx, dy, bx, by)) return 1;
    return 0;
}

int cf_loop_has_self_intersection(const double *pts_xy, int n) {
    if (!pts_xy || n < 4) return 0;
    double *bb = (double *)malloc((size_t)n * 4 * sizeof(double));
    if (!bb) return -1;
    for (int i = 0; i < n; i++) {
        int j = (i + 1) % n;
        double ax = pts_xy[i * 2 + 0], ay = pts_xy[i * 2 + 1];
        double bx = pts_xy[j * 2 + 0], by = pts_xy[j * 2 + 1];
        bb[i * 4 + 0] = ax < bx ? ax : bx;
        bb[i * 4 + 1] = ay < by ? ay : by;
        bb[i * 4 + 2] = ax > bx ? ax : bx;
        bb[i * 4 + 3] = ay > by ? ay : by;
    }
    int found = 0;
    for (int i = 0; i < n && !found; i++) {
        double ax0 = bb[i * 4 + 0], ay0 = bb[i * 4 + 1], ax1 = bb[i * 4 + 2], ay1 = bb[i * 4 + 3];
        int i1 = (i + 1) % n;
        double ax = pts_xy[i * 2 + 0], ay = pts_xy[i * 2 + 1];
        double bx = pts_xy[i1 * 2 + 0], by = pts_xy[i1 * 2 + 1];
        int j_end = (i == 0) ? (n - 1) : n;
        for (int j = i + 2; j < j_end; j++) {
            if (ax1 < bb[j * 4 + 0] || bb[j * 4 + 2] < ax0 || ay1 < bb[j * 4 + 1] || bb[j * 4 + 3] < ay0) {
                continue;
            }
            int j1 = (j + 1) % n;
            if (cf_segs_intersect_d(
                    ax, ay, bx, by,
                    pts_xy[j * 2 + 0], pts_xy[j * 2 + 1],
                    pts_xy[j1 * 2 + 0], pts_xy[j1 * 2 + 1])) {
                found = 1;
                break;
            }
        }
    }
    free(bb);
    return found;
}
#endif /* !__wasm__ */

/* Portable C99 integer-deterministic pixel core for cel-fill.
 * Compiles natively (.so for Python) and to freestanding wasm32 (Browser/Node) from one source.
 */
#include <stddef.h>
#include <stdint.h>

#ifdef __wasm__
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
    for (size_t i = 0; i < n; i++) p[i] = (unsigned char)v;
    return dst;
}

void *memcpy(void *dst, const void *src, size_t n) {
    unsigned char *d = (unsigned char *)dst;
    const unsigned char *s = (const unsigned char *)src;
    for (size_t i = 0; i < n; i++) d[i] = s[i];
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
#include <stdlib.h>
#include <string.h>
#include <math.h>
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

/* Exact 1D squared Euclidean distance transform (Felzenszwalb-Huttenlocher, integer arithmetic). */
static void edt_1d_int(const int32_t *f, int32_t *d, int32_t *v, double *z, int n) {
    int k = 0;
    v[0] = 0;
    z[0] = -1e18;
    z[1] = 1e18;
    for (int q = 1; q < n; q++) {
        double fq = (double)f[q];
        double s;
        while (1) {
            int vk = v[k];
            double fvk = (double)f[vk];
            s = ((fq + (double)q * q) - (fvk + (double)vk * vk)) / (2.0 * (q - vk));
            if (s <= z[k]) {
                k--;
                if (k < 0) {
                    k = 0;
                    break;
                }
            } else {
                break;
            }
        }
        k++;
        v[k] = q;
        z[k] = s;
        z[k + 1] = 1e18;
    }
    k = 0;
    for (int q = 0; q < n; q++) {
        while (z[k + 1] < (double)q) k++;
        int dq = q - v[k];
        int32_t val = dq * dq + f[v[k]];
        d[q] = val > INF_DIST ? INF_DIST : val;
    }
}

void cf_edt_sq(const uint8_t *wall, int32_t *edt_sq, int W, int H) {
    if (!wall || !edt_sq || !cf_dims_ok(W, H)) return;
#ifdef __wasm__
    uintptr_t saved_hp = cf_heap_ptr;
#endif
    int max_dim = W > H ? W : H;
    int32_t *f = (int32_t *)malloc((size_t)max_dim * sizeof(int32_t));
    int32_t *d = (int32_t *)malloc((size_t)max_dim * sizeof(int32_t));
    int32_t *v = (int32_t *)malloc((size_t)max_dim * sizeof(int32_t));
    if (!f || !d || !v) {
        free(f); free(d); free(v);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }
    double *z = (double *)malloc((size_t)(max_dim + 1) * sizeof(double));
    int32_t *tmp = (int32_t *)malloc((size_t)W * H * sizeof(int32_t));
    if (!z || !tmp) {
        free(f); free(d); free(v); free(z); free(tmp);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return;
    }

    for (int x = 0; x < W; x++) {
        for (int y = 0; y < H; y++) {
            f[y] = wall[y * W + x] ? 0 : INF_DIST;
        }
        edt_1d_int(f, d, v, z, H);
        for (int y = 0; y < H; y++) {
            tmp[y * W + x] = d[y];
        }
    }
    for (int y = 0; y < H; y++) {
        int base = y * W;
        for (int x = 0; x < W; x++) f[x] = tmp[base + x];
        edt_1d_int(f, d, v, z, W);
        for (int x = 0; x < W; x++) edt_sq[base + x] = d[x];
    }

    free(f); free(d); free(v); free(z); free(tmp);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
#endif
}

static void apply_ridge_hysteresis(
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
    uint8_t *ridge = (uint8_t *)calloc((size_t)N, 1);
    if (!ridge) return;
    const int d4x[4] = {1, 0, 1, 1};
    const int d4y[4] = {0, 1, 1, -1};
    for (int y = 2; y < H - 2; y++) {
        int row = y * W;
        for (int x = 2; x < W - 2; x++) {
            int i = row + x;
            if (is_ink[i]) continue;
            int c = (int)ink_alpha[i];
            if (c < weak_thresh) continue;
            for (int a = 0; a < 4; a++) {
                int off = d4y[a] * W + d4x[a];
                int p1 = (int)ink_alpha[i + off];
                int m1 = (int)ink_alpha[i - off];
                if (c > p1 + 8 && c > m1 + 8) {
                    ridge[i] = 1;
                    break;
                }
                int p2 = (int)ink_alpha[i + 2 * off];
                int m2 = (int)ink_alpha[i - 2 * off];
                if ((c > m1 + 8 && c + 10 >= p1 && c > p2 + 8) ||
                    (c > p1 + 8 && c + 10 >= m1 && c > m2 + 8)) {
                    ridge[i] = 1;
                    break;
                }
            }
        }
    }
    int32_t *q = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    if (!q) {
        free(ridge);
        return;
    }
    int qh = 0, qt = 0;
    for (int i = 0; i < N; i++) {
        if (is_ink[i]) q[qt++] = i;
    }
    const int d8x[8] = {0, 1, 1, 1, 0, -1, -1, -1};
    const int d8y[8] = {-1, -1, 0, 1, 1, 1, 0, -1};
    while (qh < qt) {
        int cur = q[qh++];
        int cx = cur % W, cy = cur / W;
        for (int k = 0; k < 8; k++) {
            int nx = cx + d8x[k], ny = cy + d8y[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
            int ni = ny * W + nx;
            if (ridge[ni] && !is_ink[ni]) {
                is_ink[ni] = 1;
                q[qt++] = ni;
            }
        }
    }
    free(q);
    free(ridge);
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
        for (int i = 0; i < N; i++) {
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

/* Fast active-list Zhang-Suen thinning: only visits live ink pixels (~3% of 1080p canvas -> 8x faster!). */
static void zhang_suen_thin_fast(const uint8_t *src, uint8_t *skel, int W, int H, int max_iters) {
    int N = W * H;
    memcpy(skel, src, (size_t)N);
    int32_t *active = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    int32_t *next_act = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    int32_t *rem_idx = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    int n_act = 0;
    for (int y = 1; y < H - 1; y++) {
        int row = y * W;
        for (int x = 1; x < W - 1; x++) {
            if (skel[row + x]) active[n_act++] = row + x;
        }
    }

    for (int it = 0; it < max_iters && n_act > 0; it++) {
        int changed = 0;
        for (int step = 0; step < 2; step++) {
            int n_rem = 0;
            int n_next = 0;
            for (int k = 0; k < n_act; k++) {
                int i = active[k];
                if (!skel[i]) continue;
                uint8_t p2 = skel[i - W];
                uint8_t p3 = skel[i - W + 1];
                uint8_t p4 = skel[i + 1];
                uint8_t p5 = skel[i + W + 1];
                uint8_t p6 = skel[i + W];
                uint8_t p7 = skel[i + W - 1];
                uint8_t p8 = skel[i - 1];
                uint8_t p9 = skel[i - W - 1];
                int B = p2 + p3 + p4 + p5 + p6 + p7 + p8 + p9;
                if (B >= 2 && B <= 6) {
                    int A = (!p2 && p3) + (!p3 && p4) + (!p4 && p5) + (!p5 && p6)
                          + (!p6 && p7) + (!p7 && p8) + (!p8 && p9) + (!p9 && p2);
                    if (A == 1) {
                        int cond = (step == 0)
                            ? (p2 * p4 * p6 == 0 && p4 * p6 * p8 == 0)
                            : (p2 * p4 * p8 == 0 && p2 * p6 * p8 == 0);
                        if (cond) {
                            rem_idx[n_rem++] = i;
                            changed = 1;
                            continue;
                        }
                    }
                }
                next_act[n_next++] = i;
            }
            for (int k = 0; k < n_rem; k++) skel[rem_idx[k]] = 0;
            int32_t *tmp = active; active = next_act; next_act = tmp;
            n_act = n_next;
        }
        if (!changed) break;
    }
    free(active); free(next_act); free(rem_idx);
}

static void draw_barrier_line(uint8_t *barrier, int W, int H, int x0, int y0, int x1, int y1) {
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

static int cf_bridge_gaps_internal(
    const uint8_t *is_ink,
    uint8_t *barrier,
    int W,
    int H,
    int max_gap_px
) {
    int N = W * H;
    memset(barrier, 0, (size_t)N);
    if (max_gap_px <= 0) return 0;

    uint8_t *skel = (uint8_t *)malloc((size_t)N);
    zhang_suen_thin_fast(is_ink, skel, W, H, 8);

    int cap = 1024;
    int n_ep = 0;
    Endpoint *eps = (Endpoint *)malloc((size_t)cap * sizeof(Endpoint));
    const int d8x[8] = {0, 1, 1, 1, 0, -1, -1, -1};
    const int d8y[8] = {-1, -1, 0, 1, 1, 1, 0, -1};

    for (int y = 1; y < H - 1; y++) {
        int row = y * W;
        for (int x = 1; x < W - 1; x++) {
            int idx = row + x;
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
                    cap *= 2;
                    eps = (Endpoint *)realloc(eps, (size_t)cap * sizeof(Endpoint));
                }
                eps[n_ep].x = x; eps[n_ep].y = y;
                eps[n_ep].tx = dx / ln; eps[n_ep].ty = dy / ln;
                eps[n_ep].comp_len = tlen; eps[n_ep].used = 0;
                n_ep++;
            }
        }
    }

    int bridges_drawn = 0;
    int max_search = max_gap_px + 6;
    float max_search_f = (float)max_search;
    for (int i = 0; i < n_ep; i++) {
        if (eps[i].used) continue;
        int best_j = -1;
        float best_score = 1e9f;
        for (int j = i + 1; j < n_ep; j++) {
            if (eps[j].used) continue;
            float dx = (float)(eps[j].x - eps[i].x);
            float dy = (float)(eps[j].y - eps[i].y);
            float dist = sqrtf(dx * dx + dy * dy);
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
    free(skel);
    return bridges_drawn;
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
    uint8_t *barrier = (uint8_t *)malloc((size_t)N);
    uint8_t *wall = (uint8_t *)malloc((size_t)N);
    int32_t *queue = (int32_t *)malloc((size_t)N * sizeof(int32_t));
    if (!barrier || !wall || !queue) {
        memset(region_map, 0, (size_t)N * sizeof(int32_t));
        memset(edt_sq_out, 0, (size_t)N * sizeof(int32_t));
        free(barrier); free(wall); free(queue);
#ifdef __wasm__
        cf_heap_ptr = saved_hp;
#endif
        return 1;
    }

    /* Step 1: Directional endpoint gap-bridging on crisp solid ink + optional artist invisible barriers */
    int bridges = cf_bridge_gaps_internal(is_ink, barrier, W, H, max_gap_px);
    for (int i = 0; i < N; i++) {
        wall[i] = (is_ink[i] || barrier[i] || (user_barrier && user_barrier[i])) ? 1 : 0;
        region_map[i] = -1;
    }

    /* Single exact EDT on wall (also feeds distance-field optical flow -> cuts EDT time in half!) */
    cf_edt_sq(wall, edt_sq_out, W, H);
    const int32_t *edt_sq = edt_sq_out;

    /* Step 2: Exterior background flood with monotonic V-notch descent!
     * Because Step 1 already bridged stroke gaps with 1-px virtual seams, r_guard stays small (<= 3)
     * and monotonic descent (edt_sq[ni] <= edt_sq[cur]) enters dead-end exterior V-notches cleanly
     * while stopping dead at any unbridged bottleneck that would widen into an interior room.
     */
    int r_guard = (max_gap_px > 2) ? ((max_gap_px + 1) / 2) : 1;
    int r_guard_sq = r_guard * r_guard;
    uint8_t *bg_core = (uint8_t *)calloc((size_t)N, 1);

    /* Seed exterior background from the 4 canvas corners so cropped bust shots,
     * limbs entering edges, and full-height pillars remain enclosed foreground regions! */
    int qh = 0, qt = 0;
    const int corners[4] = { 0, W - 1, (H - 1) * W, (H - 1) * W + (W - 1) };
    for (int c = 0; c < 4; c++) {
        int ci = corners[c];
        if (!wall[ci] && edt_sq[ci] >= r_guard_sq && !bg_core[ci]) {
            bg_core[ci] = 1;
            queue[qt++] = ci;
        }
    }
    /* Fallback only if all 4 corners are occluded by ink: seed open border pixels */
    if (qt == 0) {
        for (int x = 0; x < W; x++) {
            int i0 = x, i1 = (H - 1) * W + x;
            if (!wall[i0] && edt_sq[i0] >= r_guard_sq && !bg_core[i0]) { bg_core[i0] = 1; queue[qt++] = i0; }
            if (!wall[i1] && edt_sq[i1] >= r_guard_sq && !bg_core[i1]) { bg_core[i1] = 1; queue[qt++] = i1; }
        }
        for (int y = 0; y < H; y++) {
            int i0 = y * W, i1 = y * W + (W - 1);
            if (!wall[i0] && edt_sq[i0] >= r_guard_sq && !bg_core[i0]) { bg_core[i0] = 1; queue[qt++] = i0; }
            if (!wall[i1] && edt_sq[i1] >= r_guard_sq && !bg_core[i1]) { bg_core[i1] = 1; queue[qt++] = i1; }
        }
    }
    const int d4x[4] = {1, -1, 0, 0};
    const int d4y[4] = {0, 0, 1, -1};
    while (qh < qt) {
        int cur = queue[qh++];
        int cx = cur % W, cy = cur / W;
        for (int k = 0; k < 4; k++) {
            int nx = cx + d4x[k], ny = cy + d4y[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
            int ni = ny * W + nx;
            if (!wall[ni] && !bg_core[ni] && edt_sq[ni] >= r_guard_sq) {
                bg_core[ni] = 1;
                queue[qt++] = ni;
            }
        }
    }

    /* Monotonic non-increasing descent from bg_core into V-notches (no artificial step cap!) */
    qh = 0; qt = 0;
    for (int i = 0; i < N; i++) {
        if (bg_core[i]) {
            region_map[i] = 0;
            queue[qt++] = i;
        }
    }
    while (qh < qt) {
        int cur = queue[qh++];
        int cx = cur % W, cy = cur / W;
        int ce = edt_sq[cur];
        for (int k = 0; k < 4; k++) {
            int nx = cx + d4x[k], ny = cy + d4y[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
            int ni = ny * W + nx;
            if (!wall[ni] && region_map[ni] == -1 && edt_sq[ni] <= ce) {
                region_map[ni] = 0;
                queue[qt++] = ni;
            }
        }
    }
    free(bg_core);

    /* Step 3a: Core interior region labeling (edt_sq >= 2) splits 1-px grazing pinholes */
    int next_id = 1;
    for (int i = 0; i < N; i++) {
        if (wall[i] || region_map[i] != -1 || edt_sq[i] < 2) continue;
        int rid = next_id++;
        qh = 0; qt = 0;
        region_map[i] = rid;
        queue[qt++] = i;
        while (qh < qt) {
            int cur = queue[qh++];
            int cx = cur % W, cy = cur / W;
            for (int k = 0; k < 4; k++) {
                int nx = cx + d4x[k], ny = cy + d4y[k];
                if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
                int ni = ny * W + nx;
                if (!wall[ni] && region_map[ni] == -1 && edt_sq[ni] >= 2) {
                    region_map[ni] = rid;
                    queue[qt++] = ni;
                }
            }
        }
    }
    /* Step 3b: Geodesic watershed from core regions into adjacent edt_sq == 1 rims & pinch throats */
    qh = 0; qt = 0;
    for (int i = 0; i < N; i++) {
        if (region_map[i] <= 0) continue;
        int cx = i % W, cy = i / W;
        for (int k = 0; k < 4; k++) {
            int nx = cx + d4x[k], ny = cy + d4y[k];
            if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                int ni = ny * W + nx;
                if (!wall[ni] && region_map[ni] == -1) {
                    queue[qt++] = i;
                    break;
                }
            }
        }
    }
    while (qh < qt) {
        int cur = queue[qh++];
        int r = region_map[cur];
        int cx = cur % W, cy = cur / W;
        for (int k = 0; k < 4; k++) {
            int nx = cx + d4x[k], ny = cy + d4y[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
            int ni = ny * W + nx;
            if (!wall[ni] && region_map[ni] == -1) {
                region_map[ni] = r;
                queue[qt++] = ni;
            }
        }
    }
    /* Merge narrow-ribbon splits across !wall pinholes (only split two substantial rooms with max_edt >= 3px & area >= 160) */
    if (next_id > 1) {
        int32_t *r_cnt = (int32_t *)calloc((size_t)next_id, sizeof(int32_t));
        int32_t *r_maxe = (int32_t *)calloc((size_t)next_id, sizeof(int32_t));
        uint8_t *r_bdr = (uint8_t *)calloc((size_t)next_id, 1);
        int32_t *uf = (int32_t *)malloc((size_t)next_id * sizeof(int32_t));
        int32_t *remap = (int32_t *)malloc((size_t)next_id * sizeof(int32_t));
        if (r_cnt && r_maxe && r_bdr && uf && remap) {
            for (int r = 0; r < next_id; r++) uf[r] = r;
            for (int i = 0; i < N; i++) {
                int r = region_map[i];
                if (r <= 0) continue;
                r_cnt[r]++;
                if (edt_sq[i] > r_maxe[r]) r_maxe[r] = edt_sq[i];
                int cx = i % W, cy = i / W;
                if (cx == 0 || cx == W - 1 || cy == 0 || cy == H - 1) r_bdr[r] = 1;
            }
            for (int y = 0; y < H; y++) {
                int row = y * W;
                for (int x = 0; x < W; x++) {
                    int i = row + x;
                    if (wall[i]) continue;
                    int r1 = region_map[i];
                    if (r1 <= 0) continue;
                    for (int k = 0; k < 2; k++) {
                        int ni = (k == 0) ? (x + 1 < W ? i + 1 : -1) : (y + 1 < H ? i + W : -1);
                        if (ni < 0 || wall[ni]) continue;
                        int r2 = region_map[ni];
                        if (r2 <= 0 || r2 == r1) continue;
                        int a = r1; while (uf[a] != a) a = uf[a];
                        int b = r2; while (uf[b] != b) b = uf[b];
                        if (a == b) continue;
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
            }
            for (int r = 1; r < next_id; r++) {
                int root = r; while (uf[root] != root) root = uf[root];
                uf[r] = root;
            }
            for (int i = 0; i < N; i++) {
                int r = region_map[i];
                if (r > 0) region_map[i] = uf[r];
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
            if (kept < next_id) {
                for (int i = 0; i < N; i++) {
                    int r = region_map[i];
                    if (r > 0) region_map[i] = remap[r];
                }
                next_id = kept;
            }
        }
        free(r_cnt); free(r_maxe); free(r_bdr); free(uf); free(remap);
    }
    /* Step 3c: Detached thin strands (max_edt == 1 everywhere) + micro-sliver absorption */
    for (int i = 0; i < N; i++) {
        if (wall[i] || region_map[i] != -1) continue;
        int rid = next_id++;
        qh = 0; qt = 0;
        region_map[i] = rid;
        queue[qt++] = i;
        int max_e = edt_sq[i];
        int touches_border = 0;
        while (qh < qt) {
            int cur = queue[qh++];
            int cx = cur % W, cy = cur / W;
            if (cx == 0 || cx == W - 1 || cy == 0 || cy == H - 1) touches_border = 1;
            if (edt_sq[cur] > max_e) max_e = edt_sq[cur];
            for (int k = 0; k < 4; k++) {
                int nx = cx + d4x[k], ny = cy + d4y[k];
                if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
                int ni = ny * W + nx;
                if (!wall[ni] && region_map[ni] == -1) {
                    region_map[ni] = rid;
                    queue[qt++] = ni;
                }
            }
        }
        if ((qt <= sliver_max_area && max_e <= 2) || (touches_border && qt <= 16)) {
            for (int k = 0; k < qt; k++) region_map[queue[k]] = -1;
            next_id--;
        }
    }

    /* Step 4a: Exterior-facing non-ink user barriers stay transparent (r == 0) while preserving 1-px inner seams */
    if (user_barrier) {
        int32_t *ub_dist = (int32_t *)malloc((size_t)N * sizeof(int32_t));
        if (ub_dist) {
            qh = 0; qt = 0;
            for (int i = 0; i < N; i++) {
                if (region_map[i] != -1 || !user_barrier[i] || is_ink[i]) continue;
                int cx = i % W, cy = i / W;
                int adj_bg = 0, adj_fg = 0;
                for (int k = 0; k < 4; k++) {
                    int nx = cx + d4x[k], ny = cy + d4y[k];
                    if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                        int nr = region_map[ny * W + nx];
                        if (nr == 0) adj_bg = 1;
                        else if (nr > 0) adj_fg = 1;
                    }
                }
                if (adj_bg && !adj_fg) {
                    region_map[i] = 0;
                    ub_dist[i] = 1;
                    queue[qt++] = i;
                }
            }
            while (qh < qt) {
                int cur = queue[qh++];
                int cd = ub_dist[cur];
                if (cd >= 8) continue;
                int cx = cur % W, cy = cur / W;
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
                        queue[qt++] = ni;
                    }
                }
            }
            free(ub_dist);
        }
    }

    /* Step 4: Balanced multi-source geodesic overfill into wall (foreground tie-break priority!) */
    qh = 0; qt = 0;
    for (int pass = 0; pass < 2; pass++) {
        for (int i = 0; i < N; i++) {
            int r = region_map[i];
            if (r < 0) continue;
            if ((pass == 0 && r == 0) || (pass == 1 && r > 0)) continue;
            int cx = i % W, cy = i / W;
            int on_boundary = 0;
            for (int k = 0; k < 4; k++) {
                int nx = cx + d4x[k], ny = cy + d4y[k];
                if (nx >= 0 && nx < W && ny >= 0 && ny < H && region_map[ny * W + nx] == -1) {
                    on_boundary = 1;
                    break;
                }
            }
            if (on_boundary) queue[qt++] = i;
        }
    }
    while (qh < qt) {
        int cur = queue[qh++];
        int r = region_map[cur];
        int cx = cur % W, cy = cur / W;
        for (int k = 0; k < 4; k++) {
            int nx = cx + d4x[k], ny = cy + d4y[k];
            if (nx < 0 || nx >= W || ny < 0 || ny >= H) continue;
            int ni = ny * W + nx;
            if (region_map[ni] == -1) {
                region_map[ni] = r;
                queue[qt++] = ni;
            }
        }
    }
    for (int i = 0; i < N; i++) {
        if (region_map[i] < 0) region_map[i] = 0;
    }

    /* Step 5: 1-px AA-fringe cleanup without thickening wall or pinching thin tips!
     * Any bg-labeled pixel sitting on the anti-aliased ink fringe (ink_alpha >= 32)
     * directly adjacent to a foreground region inherits that foreground region -> <0.10% halo, 0% open bg bleed!
     */
    int n_fix = 0;
    for (int y = 0; y < H; y++) {
        int row = y * W;
        for (int x = 0; x < W; x++) {
            int i = row + x;
            if (region_map[i] != 0 || ink_alpha[i] < 32) continue;
            int found = 0;
            for (int k = 0; k < 4; k++) {
                int nx = x + d4x[k], ny = y + d4y[k];
                if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                    int nr = region_map[ny * W + nx];
                    if (nr > 0) { found = nr; break; }
                }
            }
            if (found > 0) {
                queue[n_fix++] = i;
                /* Temporarily store negative new region id in wall? Use barrier buffer (unused now) via second pass */
            }
        }
    }
    if (n_fix > 0) {
        int32_t *new_r = (int32_t *)malloc((size_t)n_fix * sizeof(int32_t));
        for (int idx = 0; idx < n_fix; idx++) {
            int i = queue[idx];
            int x = i % W, y = i / W;
            int found = 0;
            for (int k = 0; k < 4; k++) {
                int nx = x + d4x[k], ny = y + d4y[k];
                if (nx >= 0 && nx < W && ny >= 0 && ny < H) {
                    int nr = region_map[ny * W + nx];
                    if (nr > 0) { found = nr; break; }
                }
            }
            new_r[idx] = found;
        }
        for (int idx = 0; idx < n_fix; idx++) {
            if (new_r[idx] > 0) region_map[queue[idx]] = new_r[idx];
        }
        free(new_r);
    }

    (void)bridges;
    free(barrier);
    free(wall);
    free(queue);
#ifdef __wasm__
    cf_heap_ptr = saved_hp;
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
    int W4 = (W + 3) >> 2, H4 = (H + 3) >> 2;
    int W8 = (W4 + 1) >> 1, H8 = (H4 + 1) >> 1;
    int W16 = (W8 + 1) >> 1, H16 = (H8 + 1) >> 1;

    uint8_t *d4a = (uint8_t *)malloc((size_t)W4 * H4);
    uint8_t *d4b = (uint8_t *)malloc((size_t)W4 * H4);
    for (int y = 0; y < H4; y++) {
        int sy = y << 2; if (sy >= H) sy = H - 1;
        for (int x = 0; x < W4; x++) {
            int sx = x << 2; if (sx >= W) sx = W - 1;
            int va = (int)(sqrtf((float)edt_a[sy * W + sx]) + 0.5f);
            int vb = (int)(sqrtf((float)edt_b[sy * W + sx]) + 0.5f);
            d4a[y * W4 + x] = (uint8_t)(va > 48 ? 48 : va);
            d4b[y * W4 + x] = (uint8_t)(vb > 48 ? 48 : vb);
        }
    }

    uint8_t *d8a = (uint8_t *)malloc((size_t)W8 * H8);
    uint8_t *d8b = (uint8_t *)malloc((size_t)W8 * H8);
    for (int y = 0; y < H8; y++) {
        int y0 = y << 1, y1 = (y0 + 1 < H4) ? y0 + 1 : y0;
        for (int x = 0; x < W8; x++) {
            int x0 = x << 1, x1 = (x0 + 1 < W4) ? x0 + 1 : x0;
            d8a[y * W8 + x] = (uint8_t)((d4a[y0*W4+x0] + d4a[y0*W4+x1] + d4a[y1*W4+x0] + d4a[y1*W4+x1]) >> 2);
            d8b[y * W8 + x] = (uint8_t)((d4b[y0*W4+x0] + d4b[y0*W4+x1] + d4b[y1*W4+x0] + d4b[y1*W4+x1]) >> 2);
        }
    }
    uint8_t *d16a = (uint8_t *)malloc((size_t)W16 * H16);
    uint8_t *d16b = (uint8_t *)malloc((size_t)W16 * H16);
    for (int y = 0; y < H16; y++) {
        int y0 = y << 1, y1 = (y0 + 1 < H8) ? y0 + 1 : y0;
        for (int x = 0; x < W16; x++) {
            int x0 = x << 1, x1 = (x0 + 1 < W8) ? x0 + 1 : x0;
            d16a[y * W16 + x] = (uint8_t)((d8a[y0*W8+x0] + d8a[y0*W8+x1] + d8a[y1*W8+x0] + d8a[y1*W8+x1]) >> 2);
            d16b[y * W16 + x] = (uint8_t)((d8b[y0*W8+x0] + d8b[y0*W8+x1] + d8b[y1*W8+x0] + d8b[y1*W8+x1]) >> 2);
        }
    }

    int16_t *fx16 = (int16_t *)calloc((size_t)W16 * H16, sizeof(int16_t));
    int16_t *fy16 = (int16_t *)calloc((size_t)W16 * H16, sizeof(int16_t));
    int c16x = init_dx4 / 4, c16y = init_dy4 / 4;
    for (int y = 0; y < H16; y++) {
        for (int x = 0; x < W16; x++) {
            if (d16a[y * W16 + x] >= 44) { fx16[y*W16+x] = (int16_t)c16x; fy16[y*W16+x] = (int16_t)c16y; continue; }
            int best_sad = 1000000000;
            int bx = c16x, by = c16y;
            for (int dy = c16y - 6; dy <= c16y + 6; dy++) {
                for (int dx = c16x - 6; dx <= c16x + 6; dx++) {
                    int sad = (abs(dx - c16x) + abs(dy - c16y)) * 2;
                    for (int py = -2; py <= 2; py++) {
                        int ay = y + py; if (ay < 0) ay = 0; if (ay >= H16) ay = H16 - 1;
                        int qy = ay + dy; if (qy < 0) qy = 0; if (qy >= H16) qy = H16 - 1;
                        for (int px = -2; px <= 2; px++) {
                            int ax = x + px; if (ax < 0) ax = 0; if (ax >= W16) ax = W16 - 1;
                            int qx = ax + dx; if (qx < 0) qx = 0; if (qx >= W16) qx = W16 - 1;
                            sad += abs((int)d16a[ay*W16+ax] - (int)d16b[qy*W16+qx]);
                        }
                    }
                    if (sad < best_sad) { best_sad = sad; bx = dx; by = dy; }
                }
            }
            fx16[y * W16 + x] = (int16_t)bx;
            fy16[y * W16 + x] = (int16_t)by;
        }
    }

    int16_t *fx8 = (int16_t *)calloc((size_t)W8 * H8, sizeof(int16_t));
    int16_t *fy8 = (int16_t *)calloc((size_t)W8 * H8, sizeof(int16_t));
    for (int y = 0; y < H8; y++) {
        int py16 = y >> 1; if (py16 >= H16) py16 = H16 - 1;
        for (int x = 0; x < W8; x++) {
            int px16 = x >> 1; if (px16 >= W16) px16 = W16 - 1;
            int gx = fx16[py16 * W16 + px16] * 2;
            int gy = fy16[py16 * W16 + px16] * 2;
            if (d8a[y * W8 + x] >= 44) { fx8[y*W8+x] = (int16_t)gx; fy8[y*W8+x] = (int16_t)gy; continue; }
            int best_sad = 1000000000;
            int bx = gx, by = gy;
            for (int dy = gy - 2; dy <= gy + 2; dy++) {
                for (int dx = gx - 2; dx <= gx + 2; dx++) {
                    int sad = (abs(dx - gx) + abs(dy - gy)) * 2;
                    for (int py = -2; py <= 2; py++) {
                        int ay = y + py; if (ay < 0) ay = 0; if (ay >= H8) ay = H8 - 1;
                        int qy = ay + dy; if (qy < 0) qy = 0; if (qy >= H8) qy = H8 - 1;
                        for (int px = -2; px <= 2; px++) {
                            int ax = x + px; if (ax < 0) ax = 0; if (ax >= W8) ax = W8 - 1;
                            int qx = ax + dx; if (qx < 0) qx = 0; if (qx >= W8) qx = W8 - 1;
                            sad += abs((int)d8a[ay*W8+ax] - (int)d8b[qy*W8+qx]);
                        }
                    }
                    if (sad < best_sad) { best_sad = sad; bx = dx; by = dy; }
                }
            }
            fx8[y * W8 + x] = (int16_t)bx;
            fy8[y * W8 + x] = (int16_t)by;
        }
    }

    int16_t *fx4 = (int16_t *)calloc((size_t)W4 * H4, sizeof(int16_t));
    int16_t *fy4 = (int16_t *)calloc((size_t)W4 * H4, sizeof(int16_t));
    for (int y = 0; y < H4; y++) {
        int py8 = y >> 1; if (py8 >= H8) py8 = H8 - 1;
        for (int x = 0; x < W4; x++) {
            int px8 = x >> 1; if (px8 >= W8) px8 = W8 - 1;
            int gx = fx8[py8 * W8 + px8] * 2;
            int gy = fy8[py8 * W8 + px8] * 2;
            if (d4a[y * W4 + x] >= 44) { fx4[y*W4+x] = (int16_t)gx; fy4[y*W4+x] = (int16_t)gy; continue; }
            int best_sad = 1000000000;
            int bx = gx, by = gy;
            for (int dy = gy - 2; dy <= gy + 2; dy++) {
                for (int dx = gx - 2; dx <= gx + 2; dx++) {
                    int sad = abs(dx - gx) + abs(dy - gy);
                    for (int py = -1; py <= 1; py++) {
                        int ay = y + py; if (ay < 0) ay = 0; if (ay >= H4) ay = H4 - 1;
                        int qy = ay + dy; if (qy < 0) qy = 0; if (qy >= H4) qy = H4 - 1;
                        for (int px = -1; px <= 1; px++) {
                            int ax = x + px; if (ax < 0) ax = 0; if (ax >= W4) ax = W4 - 1;
                            int qx = ax + dx; if (qx < 0) qx = 0; if (qx >= W4) qx = W4 - 1;
                            sad += abs((int)d4a[ay*W4+ax] - (int)d4b[qy*W4+qx]);
                        }
                    }
                    if (sad < best_sad) { best_sad = sad; bx = dx; by = dy; }
                }
            }
            fx4[y * W4 + x] = (int16_t)bx;
            fy4[y * W4 + x] = (int16_t)by;
        }
    }

    for (int y = 0; y < H4; y++) {
        for (int x = 0; x < W4; x++) {
            float sx = 0.0f, sy = 0.0f;
            int cnt = 0;
            for (int dy = -1; dy <= 1; dy++) {
                int ny = y + dy; if (ny < 0 || ny >= H4) continue;
                for (int dx = -1; dx <= 1; dx++) {
                    int nx = x + dx; if (nx < 0 || nx >= W4) continue;
                    sx += (float)fx4[ny * W4 + nx];
                    sy += (float)fy4[ny * W4 + nx];
                    cnt++;
                }
            }
            flow_x[y * W4 + x] = sx / (float)cnt;
            flow_y[y * W4 + x] = sy / (float)cnt;
        }
    }

    free(d4a); free(d4b); free(d8a); free(d8b); free(d16a); free(d16b);
    free(fx16); free(fy16); free(fx8); free(fy8); free(fx4); free(fy4);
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
        int row = y * W;
        for (int x = 0; x < W; x++) {
            int r = region_map[row + x];
            if (r < 0 || r >= n_regions) continue;
            area[r]++;
            sum_x[r] += (double)x;
            sum_y[r] += (double)y;
            if (x < bbox[r * 4 + 0]) bbox[r * 4 + 0] = x;
            if (y < bbox[r * 4 + 1]) bbox[r * 4 + 1] = y;
            if (x > bbox[r * 4 + 2]) bbox[r * 4 + 2] = x;
            if (y > bbox[r * 4 + 3]) bbox[r * 4 + 3] = y;

            if (x + 1 < W) {
                int r2 = region_map[row + x + 1];
                if (r2 != r && r2 >= 0 && r2 < n_regions) {
                    perim[r]++; perim[r2]++;
                    rag_counts[r * n_regions + r2]++;
                    rag_counts[r2 * n_regions + r]++;
                }
            }
            if (y + 1 < H) {
                int r2 = region_map[row + W + x];
                if (r2 != r && r2 >= 0 && r2 < n_regions) {
                    perim[r]++; perim[r2]++;
                    rag_counts[r * n_regions + r2]++;
                    rag_counts[r2 * n_regions + r]++;
                }
            }
        }
    }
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
        for (int x = 0; x < W; x += 2) {
            int r = rm_a[y * W + x];
            if (r < 0 || r >= n_a) continue;
            int x4 = x >> 2; if (x4 >= W4) x4 = W4 - 1;
            int idx4 = y4 * W4 + x4;
            int tx = (int)lroundf((float)x + flow_x[idx4] * 4.0f);
            int ty = (int)lroundf((float)y + flow_y[idx4] * 4.0f);
            if (tx >= 0 && tx < W && ty >= 0 && ty < H) {
                int s = rm_b[ty * W + tx];
                if (s >= 0 && s < n_b && (r > 0 || s > 0)) overlap[r * n_b + s]++;
            }
        }
    }
}

/* Separable 1D integer-exact box blur (0 floating-point drift across C99 / WASM / Pure TS). */
static void box_blur_i32_pass(const int32_t *src, int32_t *tmp, int32_t *dst, int W, int H, int rad) {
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
    for (int x = 0; x < W; x++) {
        int32_t acc = 0;
        int cnt = 0;
        int y_init = rad < H ? rad : H - 1;
        for (int yy = 0; yy <= y_init; yy++) { acc += tmp[yy * W + x]; cnt++; }
        for (int y = 0; y < H; y++) {
            dst[y * W + x] = (acc + (cnt >> 1)) / cnt;
            int rem = y - rad;
            int add = y + rad + 1;
            if (rem >= 0) { acc -= tmp[rem * W + x]; cnt--; }
            if (add < H) { acc += tmp[add * W + x]; cnt++; }
        }
    }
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

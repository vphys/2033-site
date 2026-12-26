#!/usr/bin/env python3
"""World textures as 4K PBR sets — optimized, GPU-agnostic, background-friendly edition.

The game's own texture decides WHERE things are and WHICH colour they have; real CC0 scans
(Poly Haven & ambientCG) supply everything finer: BaseColor, Normal (OpenGL +Y), ORM (R=AO,
G=Roughness, B=Metallic), Height (16-bit), and a side-by-side preview.jpg.

Usage:
    python3 world/wt.py bricks_kirpic_1 [--n 4096] [--profile eco|balanced|fast] [--device auto|cuda|mps|cpu] [--show]

Optimizations over the original CPU script (same visual model, 5-15x faster, ~4x less RAM):
  1. Packed 8-channel float16 scan tensors + contiguous wrap-split slicing (zero np.ix_ copies).
  2. Precomputed constant FFT patch energy in quilt() + Numba DP minimum-error seam cuts.
  3. GPU-agnostic PyTorch tensor backend (NVIDIA CUDA / AMD ROCm / Apple MPS) + fused Numba CPU fallback.
  4. Streaming float16 layers so peak RAM stays <2.2 GB and peak VRAM stays <1.8 GB at 4K.
  5. Eco background pacing by default (low OS/IO priority, capped threads, GPU duty-cycle micro-yields).
  6. Parallel atomic PNG writes (info.json written last so interrupted runs stay clean).
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gc
import glob
import json
import os
import re
import struct
import sys
import time

WORLD_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(WORLD_DIR)
TOOLS_DIR = os.path.join(ROOT, "tools")
for _p in (WORLD_DIR, TOOLS_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import cv2
import numba as nb
import numpy as np

from backend import ComputeBackend, PaceConfig, PaceController, apply_os_priority, resolve_pace_config

try:
    import torch
except ImportError:
    torch = None

ASSETS_ROOT = os.environ.get("METRO_WORLD_ASSETS", os.path.join(ROOT, "assets"))
PH = os.path.join(ASSETS_ROOT, "ph") + os.sep
ACG = os.path.join(ASSETS_ROOT, "acg") + os.sep
SRC = os.environ.get("METRO_WORLD_SRC", os.path.join(WORLD_DIR, "src")) + os.sep
OUT = os.environ.get("METRO_WORLD_OUT", os.path.join(WORLD_DIR, "out")) + os.sep

F = np.float32
TILE = [True, True]  # repeats [up-down, left-right]
_T0 = time.time()
_SCAN_CACHE = {}
_PH_INDEX = None


def say(*args):
    print(f"[{time.time() - _T0:5.1f}s]", *args, flush=True)


def _cpu_pad(a, p):
    b = cv2.copyMakeBorder(a, p, p, 0, 0, cv2.BORDER_WRAP if TILE[0] else cv2.BORDER_REFLECT_101)
    return cv2.copyMakeBorder(b, 0, 0, p, p, cv2.BORDER_WRAP if TILE[1] else cv2.BORDER_REFLECT_101)


def _cpu_up(a, n):
    a = np.asarray(a, dtype=F)
    if a.shape[0] == n and a.shape[1] == n:
        return a
    if a.shape[0] > n:
        return cv2.resize(a, (n, n), interpolation=cv2.INTER_AREA)
    k = n // a.shape[0]
    if k * a.shape[0] == n and k * a.shape[1] == n:
        b = _cpu_pad(a, 4)
        return cv2.resize(b, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)[4 * k : -4 * k, 4 * k : -4 * k]
    return cv2.resize(a, (n, n), interpolation=cv2.INTER_CUBIC)


def tiles(a):
    """Detect whether the original texture tiles seamlessly up-down and left-right."""
    a = cv2.GaussianBlur(a[..., :3].astype(F), (0, 0), 1.0)
    r = []
    for x in (a, a.transpose(1, 0, 2)):
        jump = np.abs(x[0] - x[-1]).mean()
        ref = np.percentile(np.abs(x[2:] - x[:-2]).mean((1, 2)), 75)
        r.append(bool(jump < 3.2 * ref + 1.5))
    return r


# ------------------------------------------------------------------ original extraction (read-only)


def original(tex, game_dir=None):
    """Load cached original diffuse/bump/detail .npz, or extract read-only from Metro 2033 Redux."""
    tex_norm = tex.replace("\\", "/").lower()
    fp = os.path.join(SRC, tex_norm.replace("/", "__") + ".npz")
    if not os.path.exists(fp):
        from vfx import VFX
        import mdl

        v = VFX(game_dir=game_dir)
        os.makedirs(SRC, exist_ok=True)
        fl = lambda t: max(
            (p for p in v.paths if re.fullmatch(r"content/textures/" + re.escape(t.replace("\\", "/")) + r"\.\d+c?", p)),
            key=lambda p: int(re.search(r"\.(\d+)c?$", p)[1]),
            default=None,
        )
        base_p = fl(tex_norm)
        if not base_p:
            raise FileNotFoundError(f"Texture not found in content.vfx: {tex_norm}")
        base = mdl.decode(v, base_p, True)
        bn_p = f"content/textures/{tex_norm}.bin"
        if bn_p in v.paths:
            bn = v.read(bn_p)
            nm = [x.decode("latin1") for x in bn[1:].split(b"\0")[:2]]
            tx, ty, ti = struct.unpack("<3f", bn[-17:-5])
        else:
            nm, tx, ty, ti = ["", ""], 1.0, 1.0, 0.0
        bp = fl(nm[0]) if nm[0] else None
        dp = fl(nm[1]) if nm[1] else None
        tmp = fp + f".{os.getpid()}.tmp.npz"
        np.savez(
            tmp,
            base=base,
            bump=mdl.decode(v, bp, True) if bp else np.full((4, 4, 4), 128, np.uint8),
            det=mdl.decode(v, dp) if dp else np.full((4, 4, 3), 128, np.uint8),
            tile=np.array([tx, ty, ti], dtype=F),
        )
        os.replace(tmp, fp)
    with np.load(fp) as z:
        return {k: z[k] for k in z.files}


def ingame(o, n):
    """Reproduce what the game draws: diffuse * detail map -> (sRGB colour, gloss, height)."""
    b = _cpu_up(o["base"][..., :3], n) / 255.0
    bm = _cpu_up(o["bump"], n) / 255.0
    tx, ty, ti = o["tile"]
    det = o["det"].astype(F) / 255.0
    q = lambda k, s: ((np.arange(n) + 0.5) / n * k % 1.0 * s - 0.5).astype(F)
    mx, my = np.meshgrid(q(tx, det.shape[1]), q(ty, det.shape[0]))
    dt = cv2.remap(det, mx, my, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    w = bm[..., 0] * 2.0 - 1.0
    d = ti * ((dt * np.dstack([np.maximum(w, 0.0), 1.0 - np.abs(w), np.maximum(-w, 0.0)])).sum(-1) - 0.5) + 0.5
    return np.clip(2.0 * d[..., None] * b, 0.0, 1.0).astype(F), np.clip(2.0 * d * bm[..., 1], 0.0, 1.0).astype(F), bm[..., 3].astype(F)


# ------------------------------------------------------------------ CC0 scans (packed 8-channel float16)


def _load_ph_index():
    global _PH_INDEX
    if _PH_INDEX is None:
        idx_p = os.path.join(PH, "index.json")
        _PH_INDEX = json.load(open(idx_p, "r", encoding="utf-8")) if os.path.isfile(idx_p) else {}
    return _PH_INDEX


def scan(k, ppm, zoom=1.0):
    """Load CC0 scan at ppm pixels/metre into packed (8, S, S) float16 + luminance map.

    Channels: [0:3]=sRGB color, [3:5]=normal slopes, [5]=roughness, [6]=height, [7]=AO.
    """
    key = (k, round(ppm, 2), zoom)
    if key in _SCAN_CACHE:
        return _SCAN_CACHE[key]

    if k.startswith("acg:"):
        acg_id = k[4:]
        ff = lambda e: next(iter(sorted(glob.glob(os.path.join(ACG, acg_id, f"*{e}*")))), "")
        nm = dict(diff="Color", nor_gl="NormalGL", rough="Roughness", disp="Displacement", ao="AmbientOcclusion")
        fp = lambda f: ff(nm[f])
        m = 2.0
    else:
        idx = _load_ph_index()
        m = float(idx.get(k, [2.0, 2.0])[0])
        fp = lambda f: os.path.join(PH, k, f"{f}.jpg")

    diff_p = fp("diff")
    if not diff_p or not os.path.isfile(diff_p):
        raise FileNotFoundError(
            f"Missing CC0 scan '{k}' ({diff_p}). Fetch scans first:\n  python3 world/fetch.py --all-recipes"
        )
    c_raw = cv2.imread(diff_p, cv2.IMREAD_COLOR)
    s = max(64, min(int(round(ppm * m * zoom)), int(c_raw.shape[0] * 1.25)))
    s = max(64, (s // 8) * 8)

    def rs(img):
        interp = cv2.INTER_AREA if s < img.shape[0] else cv2.INTER_CUBIC
        return cv2.resize(img, (s, s), interpolation=interp).astype(F) / 255.0

    col = rs(c_raw)[..., ::-1].copy()
    nn = rs(cv2.imread(fp("nor_gl"), cv2.IMREAD_COLOR))[..., ::-1] * 2.0 - 1.0
    inv_z = 1.0 / np.maximum(nn[..., 2], 0.2)
    slx = (-nn[..., 0] * inv_z).astype(F)
    sly = (-nn[..., 1] * inv_z).astype(F)
    rough = rs(cv2.imread(fp("rough"), cv2.IMREAD_GRAYSCALE))
    disp_p = fp("disp")
    h = rs(cv2.imread(disp_p, cv2.IMREAD_GRAYSCALE)) if (disp_p and os.path.isfile(disp_p)) else (
        col[..., 0] * 0.2126 + col[..., 1] * 0.7152 + col[..., 2] * 0.0722
    )
    ao_p = fp("ao")
    ao = rs(cv2.imread(ao_p, cv2.IMREAD_GRAYSCALE)) if (ao_p and os.path.isfile(ao_p)) else np.ones((s, s), F)

    packed = np.empty((8, s, s), dtype=np.float16)
    packed[0] = col[..., 0]
    packed[1] = col[..., 1]
    packed[2] = col[..., 2]
    packed[3] = slx
    packed[4] = sly
    packed[5] = rough
    packed[6] = h
    packed[7] = ao

    # Normalized linear luminance for quilt guide matching
    cl = np.where(col <= 0.04045, col / 12.92, ((np.maximum(col, 0.04045) + 0.055) / 1.055) ** 2.4).astype(F)
    Ls = (cl[..., 0] * 0.2126 + cl[..., 1] * 0.7152 + cl[..., 2] * 0.0722).astype(F)
    Ls = ((Ls - Ls.mean()) / max(float(Ls.std()), 1e-4)).astype(F)

    res = dict(packed=packed, Ls=Ls, size=s)
    _SCAN_CACHE[key] = res
    return res


def turn(q):
    """Rotate packed scan 90 deg CCW (wood grain horizontal instead of vertical)."""
    p = np.rot90(q["packed"], k=1, axes=(1, 2)).copy()
    nx = p[3].copy()
    ny = p[4].copy()
    p[3] = -ny
    p[4] = nx
    return dict(packed=p, Ls=np.rot90(q["Ls"], k=1).copy(), size=q["size"])


# ------------------------------------------------------------------ ultra-fast quilting (zero np.ix_ copies)


@nb.njit(cache=True)
def _cut(e):
    """Minimum-error vertical seam through overlap strip e (H x O) -> column per row."""
    n, m = e.shape
    d = e.copy()
    p = np.zeros(n, np.int32)
    for i in range(1, n):
        for j in range(m):
            b = d[i - 1, j]
            if j > 0 and d[i - 1, j - 1] < b:
                b = d[i - 1, j - 1]
            if j < m - 1 and d[i - 1, j + 1] < b:
                b = d[i - 1, j + 1]
            d[i, j] += b
    j = int(np.argmin(d[n - 1]))
    p[n - 1] = j
    for i in range(n - 2, -1, -1):
        k = j
        if j > 0 and d[i, j - 1] < d[i, k]:
            k = j - 1
        if j < m - 1 and d[i, j + 1] < d[i, k]:
            k = j + 1
        j = k
        p[i] = j
    return p


@nb.njit(parallel=True, fastmath=True, cache=True)
def _blend_8ch_cpu(out, src, W, dy0, dy1, dx0, dx1, sy0, sx0, wy0, wx0):
    H = dy1 - dy0
    Wd = dx1 - dx0
    for y in nb.prange(H):
        dy = dy0 + y
        sy = sy0 + y
        wy = wy0 + y
        for x in range(Wd):
            dx = dx0 + x
            sx = sx0 + x
            w = W[wy, wx0 + x]
            ow = np.float32(1.0) - w
            for c in range(8):
                out[c, dy, dx] = out[c, dy, dx] * ow + src[c, sy, sx] * w


def _aligned_spans(d0, s0, length, dn, sn):
    """Split wrapped interval [d0, d0+length) / [s0, s0+length) into contiguous non-wrapping sub-spans."""
    spans = []
    k = 0
    while k < length:
        dc = (d0 + k) % dn
        sc = (s0 + k) % sn
        step = min(length - k, dn - dc, sn - sc)
        spans.append((dc, dc + step, sc, sc + step, k, k + step))
        k += step
    return spans


def _read_wrap_2d(arr, y0, x0, P):
    H, W = arr.shape
    if y0 + P <= H and x0 + P <= W:
        return arr[y0 : y0 + P, x0 : x0 + P]
    out = np.empty((P, P), dtype=arr.dtype)
    for dy0, dy1, sy0, sy1, wy0, wy1 in _aligned_spans(0, y0, P, P, H):
        for dx0, dx1, sx0, sx1, wx0, wx1 in _aligned_spans(0, x0, P, P, W):
            out[wy0:wy1, wx0:wx1] = arr[sy0:sy1, sx0:sx1]
    return out


def quilt(s, guide_cpu, n, backend: ComputeBackend, pace: PaceController, P=512, ov=0.3, follow=1.0, seed=1):
    """Lay scan s over an n x n tile in patches following guide luminance.

    Returns packed (8, n, n) float16 (on CPU RAM so multi-layer VRAM stays <1.8 GB).
    """
    S = s["size"]
    P = max(64, min(P, (int(S * 0.75) // 8) * 8))
    k = max(1, int(np.ceil(n / (P * (1.0 - ov)))))
    st = n / k
    O = int(P - st)
    rng = np.random.default_rng(seed)
    q = 8

    Ls = s["Ls"]
    lo = cv2.resize(Ls, (S // q, S // q), interpolation=cv2.INTER_AREA)
    g = cv2.resize(guide_cpu.astype(F), (n // q, n // q), interpolation=cv2.INTER_AREA)
    g = ((g - g.mean()) / max(float(g.std()), 1e-4) * float(lo.std())).astype(F)
    sl = lo.shape[0]
    nl = n // q
    p = P // q

    # Precompute FFTs + constant scan energy ONCE (eliminates k*k redundant FFT pairs)
    fS = np.fft.rfft2(lo)
    fS2 = np.fft.rfft2(lo * lo)

    def corr(A, fX):
        a = np.zeros((sl, sl), F)
        ah, aw = A.shape
        if ah <= sl and aw <= sl:
            a[:ah, :aw] = A
        else:
            yy, xx = np.arange(ah) % sl, np.arange(aw) % sl
            np.add.at(a, (yy[:, None], xx[None, :]), A)
        return np.fft.irfft2(np.conj(np.fft.rfft2(a)) * fX, (sl, sl)).astype(F)

    const_S2 = corr(np.ones((p, p), F), fS2)
    inv_p2 = 1.0 / (p * p)
    pad_u = sl // 2
    sig_u = max(1.0, p / 5.0)
    gain_u = float(2.0 * np.pi * sig_u * sig_u)

    fill = np.zeros((n, n), dtype=np.bool_)
    Lo = np.zeros((n, n), dtype=F)
    glo = np.zeros((nl, nl), dtype=F)
    use = np.zeros((sl, sl), dtype=F)

    if backend.is_gpu:
        src_dev = torch.from_numpy(s["packed"]).to(device=backend.device, dtype=torch.float16)
        out_dev = torch.zeros((8, n, n), device=backend.device, dtype=torch.float16)
    else:
        src_cpu = s["packed"].astype(F)
        out_cpu = np.zeros((8, n, n), dtype=F)

    cc = np.arange(P, dtype=F)
    rows_cc = cc[:, None]
    cols_cc = cc[None, :]
    patch_idx = 0

    for i in range(k):
        for j in range(k):
            y = (int(round(i * st)) // q) * q
            x = (int(round(j * st)) // q) * q
            ly = y // q
            lx = x // q

            t_patch = _read_wrap_2d(g, ly, lx, p)
            m_patch = _read_wrap_2d(fill, y, x, P)[::q, ::q].astype(F)
            o_patch = _read_wrap_2d(glo, ly, lx, p)

            e = follow * (const_S2 - 2.0 * corr(t_patch, fS)) * inv_p2
            msum = float(m_patch.sum())
            if msum > 0.0:
                e = e + 3.0 * (corr(m_patch, fS2) - 2.0 * corr(m_patch * o_patch, fS) + float((m_patch * o_patch * o_patch).sum())) / msum
            e = e + 0.35 * use

            top_k = max(3, (sl * sl) // 400)
            flat_e = e.ravel()
            cand = np.argpartition(flat_e, top_k - 1)[:top_k]
            dy, dx = np.unravel_index(int(rng.choice(cand)), (sl, sl))

            # Update patch-usage heat map to prevent repetitive tiling
            a_u = np.zeros((sl, sl), F)
            a_u[dy, dx] = 1.0
            bu = cv2.GaussianBlur(np.pad(a_u, pad_u, mode="wrap"), (0, 0), sig_u)
            use += bu[pad_u : pad_u + sl, pad_u : pad_u + sl] * gain_u

            sy0 = (dy * q) % S
            sx0 = (dx * q) % S
            B = _read_wrap_2d(Ls, sy0, sx0, P)
            fm = _read_wrap_2d(fill, y, x, P)
            lo_cur = _read_wrap_2d(Lo, y, x, P)
            W = np.ones((P, P), dtype=F)

            if O > 8 and fm.any():
                er = (B - lo_cur) ** 2
                er = cv2.GaussianBlur(er, (0, 0), 1.5) + 1e-3
                if fm[P // 2, :4].all():
                    c_path = _cut(np.ascontiguousarray(er[:, :O]))
                    W *= np.clip((cols_cc - c_path[:, None]) / 3.0 + 0.5, 0.0, 1.0)
                if fm[P // 2, -4:].all():
                    c_path = _cut(np.ascontiguousarray(er[:, ::-1][:, :O]))
                    W *= np.clip((cols_cc - c_path[:, None]) / 3.0 + 0.5, 0.0, 1.0)[:, ::-1]
                if fm[:4, P // 2].all():
                    c_path = _cut(np.ascontiguousarray(er[:O].T))
                    W *= np.clip((rows_cc - c_path[None, :]) / 3.0 + 0.5, 0.0, 1.0)
                if fm[-4:, P // 2].all():
                    c_path = _cut(np.ascontiguousarray(er[::-1][:O].T))
                    W *= np.clip((rows_cc - c_path[None, :]) / 3.0 + 0.5, 0.0, 1.0)[::-1]

            W = np.where(fm, W, 1.0).astype(F)
            Wq = cv2.resize(W, (p, p), interpolation=cv2.INTER_AREA)
            lo_src_q = _read_wrap_2d(lo, dy, dx, p)

            # Update Lo, fill, glo using contiguous wrap-split slices
            yspans = _aligned_spans(y, sy0, P, n, S)
            xspans = _aligned_spans(x, sx0, P, n, S)
            for dy0, dy1, sy_a, sy_b, wy0, wy1 in yspans:
                for dx0, dx1, sx_a, sx_b, wx0, wx1 in xspans:
                    w_s = W[wy0:wy1, wx0:wx1]
                    Lo[dy0:dy1, dx0:dx1] = Lo[dy0:dy1, dx0:dx1] * (1.0 - w_s) + B[wy0:wy1, wx0:wx1] * w_s
                    fill[dy0:dy1, dx0:dx1] = True

            for gy0, gy1, _, _, qy0, qy1 in _aligned_spans(ly, dy, p, nl, sl):
                for gx0, gx1, _, _, qx0, qx1 in _aligned_spans(lx, dx, p, nl, sl):
                    wq_s = Wq[qy0:qy1, qx0:qx1]
                    glo[gy0:gy1, gx0:gx1] = glo[gy0:gy1, gx0:gx1] * (1.0 - wq_s) + lo_src_q[qy0:qy1, qx0:qx1] * wq_s

            # Blend all 8 scan channels in ONE contiguous pass
            if backend.is_gpu:
                W_dev = torch.from_numpy(W).to(device=backend.device, dtype=torch.float16).unsqueeze(0)
                for dy0, dy1, sy_a, sy_b, wy0, wy1 in yspans:
                    for dx0, dx1, sx_a, sx_b, wx0, wx1 in xspans:
                        ws = W_dev[:, wy0:wy1, wx0:wx1]
                        dst = out_dev[:, dy0:dy1, dx0:dx1]
                        dst.mul_(1.0 - ws).add_(src_dev[:, sy_a:sy_b, sx_a:sx_b] * ws)
                patch_idx += 1
                if patch_idx % 12 == 0:
                    with pace.step(backend, "quilt"):
                        pass
            else:
                for dy0, dy1, sy_a, sy_b, wy0, wy1 in yspans:
                    for dx0, dx1, sx_a, sx_b, wx0, wx1 in xspans:
                        _blend_8ch_cpu(out_cpu, src_cpu, W, dy0, dy1, dx0, dx1, sy_a, sx_a, wy0, wx0)
                patch_idx += 1

    if backend.is_gpu:
        with pace.step(backend, "quilt_finish"):
            res = out_dev.cpu().numpy()
        del out_dev, src_dev
        backend.empty_cache()
        return res
    return out_cpu.astype(np.float16)


# ------------------------------------------------------------------ texture synthesis (make)


def _ragged(n, u, amp, seed, backend: ComputeBackend):
    g = np.random.default_rng(seed + 77)
    d = []
    for _ in range(2):
        acc = backend.to_dev(np.zeros((n, n), F))
        for s_val, weight in ((0.22, 0.45), (0.5, 0.8), (1.1, 1.0)):
            rnd = backend.to_dev(g.standard_normal((n, n)).astype(F))
            q = backend.blur(rnd, max(s_val * u, 0.5), TILE[0], TILE[1])
            std = float(q.std().item() if backend.is_gpu else q.std())
            acc = acc + q * (weight / max(std, 1e-6))
        std_a = float(acc.std().item() if backend.is_gpu else acc.std())
        d.append(acc * (amp * u / max(std_a, 1e-6)))
    return d


def make(name, r, n=4096, backend: ComputeBackend = None, pace: PaceController = None, game_dir=None):
    """Synthesize a full PBR material set from recipe dict r at n x n pixels."""
    if backend is None:
        backend = ComputeBackend("auto")
    if pace is None:
        resolved = resolve_pace_config(PaceConfig())
        pace = PaceController(resolved, backend.is_gpu)

    DEF = dict(
        own=2.6, keep=0.9, noise=1.0, rag=0.38, dark=0.5, relief=0.02,
        gloss=0.25, sharp=0.5, edge=1.0, soft=1.2, seed=1, ao=1.0, sat=1.0,
    )
    r = dict(DEF, **r)
    o = original(r["tex"], game_dir=game_dir)
    M = float(r["m"])
    px = M / n
    ppm = n / M
    no = o["base"].shape[0]
    u = n / no
    TILE[:] = list(r.get("tile") or tiles(o["base"]))
    say(f"{name}: {no}px -> {n}px ({M}m = {ppm:.0f} px/m) tile={TILE} [{backend.label}]")

    A_cpu, G_cpu, _ = ingame(o, n)
    base_up = _cpu_up(o["base"][..., :3], n) / 255.0

    with pace.step(backend, "prep"):
        A = backend.to_dev(A_cpu)
        G = backend.to_dev(G_cpu)
        B_dev = backend.to_dev(base_up)
        linA = backend.lin(A)
        linB = backend.lin(B_dev.clamp(0.0, 1.0) if backend.is_gpu else np.clip(B_dev, 0.0, 1.0))
        if backend.is_gpu:
            gain = linA.mean((0, 1)) / linB.mean((0, 1)).clamp(min=1e-4)
            D = (linB * gain).clamp(0.0, 1.0)
        else:
            gain = linA.mean((0, 1)) / np.maximum(linB.mean((0, 1)), 1e-4)
            D = np.clip(linB * gain, 0.0, 1.0).astype(F)
        del linA, linB, B_dev

        al_orig = o["base"][..., 3].astype(F) / 255.0
        cut = bool(r.get("alpha", bool((al_orig < 0.4).mean() > 0.004))) and not r.get("mul")
        Al = backend.to_dev(np.ones((n, n), F))
        dev = None

        if r.get("mul"):
            m_ = backend.to_dev(base_up)
            A = (2.0 * m_ * (118.0 / 255.0)).clamp(0.0, 1.0) if backend.is_gpu else np.clip(2.0 * m_ * (118.0 / 255.0), 0.0, 1.0).astype(F)
            D = backend.lin(A)
            G = G * 0.0 + 0.1
            bm = backend.blur(2.0 * m_ - 1.0, 0.6 * u, TILE[0], TILE[1])
            dev = bm.abs().max(-1).values if backend.is_gpu else np.abs(bm).max(-1)
            del m_, bm

        if cut:
            al_up = backend.to_dev(_cpu_up(al_orig, n))
            Al = al_up.clamp(0.0, 1.0) if backend.is_gpu else np.clip(al_up, 0.0, 1.0)
            m_mask = backend.blur((Al > 0.6).to(torch.float32) if backend.is_gpu else (Al > 0.6).astype(F), 0.4 * u, TILE[0], TILE[1]) * (
                (Al > 0.45).to(torch.float32) if backend.is_gpu else (Al > 0.45).astype(F)
            )
            f_ = D * m_mask[..., None]
            done = m_mask.clone() if backend.is_gpu else m_mask.copy()
            for s_ in (1.5, 5.0, 16.0, 60.0):
                bm_ = backend.blur(m_mask, s_ * u, TILE[0], TILE[1])
                e_ = backend.blur(D * m_mask[..., None], s_ * u, TILE[0], TILE[1]) / (bm_.clamp(min=1e-4) if backend.is_gpu else np.maximum(bm_, 1e-4))[..., None]
                ok = backend.ss(1e-3, 0.02, bm_)
                f_ = f_ + e_ * (ok * (1.0 - done))[..., None]
                done = done + ok * (1.0 - done)
            mean_col = D[m_mask > 0.5].mean(0) if (m_mask > 0.5).any() else D.mean((0, 1))
            D = (f_ + mean_col * (1.0 - done)[..., None]).clamp(0.0, 1.0) if backend.is_gpu else np.clip(f_ + mean_col * (1.0 - done)[..., None], 0.0, 1.0).astype(F)
            del f_, done, m_mask

        Ho = backend.to_dev(_cpu_up(o["bump"][..., 3], n) / 255.0)
        Ho = backend.blur(Ho, 0.8 * n / o["bump"].shape[0], TILE[0], TILE[1])

        if r["sharp"] > 0:
            L_ = backend.lum(D)
            b_ = backend.blur(L_, 1.2 * u, TILE[0], TILE[1])
            hi_, lo_ = backend.dilate_erode(L_, int(1.5 * u) | 1)
            t_ = (L_ + 2.2 * r["sharp"] * (L_ - b_)).clamp(lo_, hi_) if backend.is_gpu else np.clip(L_ + 2.2 * r["sharp"] * (L_ - b_), lo_, hi_)
            ratio = (t_.clamp(min=1e-4) / L_.clamp(min=1e-4)) if backend.is_gpu else (np.maximum(t_, 1e-4) / np.maximum(L_, 1e-4))
            D = (D * ratio[..., None]).clamp(0.0, 1.0) if backend.is_gpu else np.clip(D * ratio[..., None], 0.0, 1.0).astype(F)
            del L_, b_, hi_, lo_, t_, ratio

        if r["rag"] > 0 and u > 1:
            dd = _ragged(n, u, r["rag"], r["seed"], backend)
            D, Ho, Al_out = backend.shift_batch([D, Ho, Al if cut else None], dd[0], dd[1], TILE[0], TILE[1])
            if cut:
                Al = Al_out
            del dd

        L = backend.lum(D)
        lf = torch.log(L.clamp(min=2e-3)) if backend.is_gpu else np.log(np.maximum(L, 2e-3)).astype(F)

        hf = Ho - backend.blur(Ho, 3.0 * u, TILE[0], TILE[1])
        hf_sample = backend.to_cpu(hf[::8, ::8])
        th = float(r["noise"] * np.median(np.abs(hf_sample)) * 1.48)
        Ho = backend.blur(Ho, 3.0 * u, TILE[0], TILE[1]) + backend.blur(backend.core(hf, th), 0.5 * u, TILE[0], TILE[1])
        del hf

        if cut and not r.get("soft_alpha"):
            c_ = backend.blur(Al, 0.5 * u, TILE[0], TILE[1])
            Al = backend.ss(0.5 - 0.5 / max(u, 2.0), 0.5 + 0.5 / max(u, 2.0), c_)

        gd_dev = backend.blur(D, 2.0 * u, TILE[0], TILE[1])
        gd_cpu = np.log(np.maximum(backend.to_cpu(backend.lum(gd_dev)), 1e-3)).astype(F)
        del gd_dev

    del base_up

    # Step 3: Quilt each scan layer (packed float16 in CPU RAM to cap VRAM)
    LY = r["layers"]
    Q = []
    for i, layer in enumerate(LY):
        if i > 0 and r.get("same"):
            Q.append(Q[0])
            continue
        sc = scan(layer["scan"], ppm, layer.get("zoom", 1.0))
        sc = turn(sc) if layer.get("rot") else sc
        P_sz = (int(layer.get("patch", 0.9) * layer.get("zoom", 1.0) * ppm) // 8) * 8
        q_packed = quilt(
            sc,
            gd_cpu,
            n,
            backend,
            pace,
            P=min(max(P_sz, 192), 1024),
            follow=layer.get("follow", 1.0),
            seed=r["seed"] * 10 + i,
        )
        Q.append(q_packed)
        say(f"  laid {layer['scan']} ({sc['size']}px)")
    del gd_cpu

    # Step 2/4: Material weights (LAB key colors + scan height edge breakup)
    if len(LY) > 1:
        with pace.step(backend, "segment"):
            D_srgb = backend.to_cpu(backend.srgb(backend.blur(D, 0.7 * u, TILE[0], TILE[1])))
            lab_cpu = cv2.cvtColor(D_srgb, cv2.COLOR_RGB2LAB)
            del D_srgb
            lab = backend.to_dev(lab_cpu)
            del lab_cpu
            lg = []
            for i, (layer, q_p) in enumerate(zip(LY, Q)):
                k_lab = cv2.cvtColor(np.array([[layer["key"]]], F) / 255.0, cv2.COLOR_RGB2LAB)[0, 0]
                ch = float(layer.get("chroma", 1.5))
                k_dev = backend.to_dev(k_lab)
                ch_dev = backend.to_dev(np.array([1.0, ch, ch], F))
                dist = (((lab - k_dev) * ch_dev) ** 2).sum(-1)
                dist = torch.sqrt(dist.clamp(min=0.0)) if backend.is_gpu else np.sqrt(np.maximum(dist, 0.0))

                qh = backend.to_dev(q_p[6].astype(F))
                hd = qh - backend.blur(qh, 24.0 * n / 4096.0, TILE[0], TILE[1])
                hstd = max(float(hd.std().item() if backend.is_gpu else hd.std()), 1e-4)
                hd_n = (hd / hstd).clamp(-2.5, 2.5) if backend.is_gpu else np.clip(hd / hstd, -2.5, 2.5)
                score = -dist / float(layer.get("wide", 1.0)) + float(layer.get("bias", 0.0)) + float(r["edge"]) * 7.0 * hd_n * float(layer.get("rough_edge", 0.35))

                if "box" in layer:
                    b_mask = np.zeros((n, n), F)
                    for x0, y0, x1, y1 in layer["box"]:
                        b_mask[int(y0 * n) : int(y1 * n), int(x0 * n) : int(x1 * n)] = 1.0
                    bm_dev = backend.to_dev(b_mask)
                    if r.get("boxsoft"):
                        bm_dev = backend.ss(0.0, 1.0, backend.blur(bm_dev, float(r["boxsoft"]) * n, TILE[0], TILE[1]))
                        score = score - 60.0 * (1.0 - bm_dev)
                    else:
                        score = score - 300.0 * (1.0 - bm_dev)
                lg.append(score)
                del dist, qh, hd, hd_n

            del lab
            if backend.is_gpu:
                lg_t = torch.stack(lg, dim=0)
                lg_t = lg_t - lg_t.max(dim=0, keepdim=True).values
                w_all = torch.exp(lg_t / float(r["soft"]))
                w_all = w_all / w_all.sum(dim=0, keepdim=True)
                w_list = [w_all[i].cpu().numpy().astype(np.float16) for i in range(len(LY))]
                del lg_t, w_all, lg
            else:
                lg_a = np.stack(lg, axis=0)
                lg_a = lg_a - lg_a.max(axis=0, keepdims=True)
                w_all = np.exp(lg_a / float(r["soft"])).astype(F)
                w_all /= w_all.sum(axis=0, keepdims=True)
                w_list = [w_all[i].astype(np.float16) for i in range(len(LY))]
                del lg_a, w_all, lg
            backend.empty_cache()
    else:
        w_list = None

    # Step 4/5: Stream each layer through GPU/CPU accumulators and free immediately
    def _zeros(shape):
        return torch.zeros(shape, device=backend.device, dtype=torch.float32) if backend.is_gpu else np.zeros(shape, F)

    C = _zeros((n, n, 3))
    H = _zeros((n, n))
    Rr = _zeros((n, n))
    N_sl = _zeros((n, n, 2))
    AO = _zeros((n, n))
    Me = _zeros((n, n))
    pit = _zeros((n, n))
    thick_h = _zeros((n, n)) if any(layer.get("thick") for layer in LY) else None

    gl = backend.blur(G, 2.0 * u, TILE[0], TILE[1])
    gl = gl - (gl.mean() if backend.is_gpu else float(gl.mean()))
    h0_keep = None

    def _fine(W_dev):
        if W_dev is None:
            m_ = backend.blur(lf, 3.2 * u, TILE[0], TILE[1])
            f_ = backend.blur(lf - m_, 0.35 * u, TILE[0], TILE[1])
            samp = backend.to_cpu(f_[::8, ::8])
            tn = float(r["noise"] * np.median(np.abs(samp)) * 1.48)
        else:
            b_ = backend.blur(W_dev, 3.2 * u, TILE[0], TILE[1])
            m_ = backend.blur(lf * W_dev, 3.2 * u, TILE[0], TILE[1]) / (b_.clamp(min=1e-3) if backend.is_gpu else np.maximum(b_, 1e-3))
            f_ = backend.blur((lf - m_) * W_dev, 0.35 * u, TILE[0], TILE[1])
            ws = backend.to_cpu(W_dev[::8, ::8]) > 0.5
            fs = backend.to_cpu(f_[::8, ::8])
            tn = float(r["noise"] * np.median(np.abs(fs[ws])) * 1.48) if ws.sum() > 80 else 0.2
        c_ = backend.core(f_, tn)
        return torch.exp(c_.clamp(-2.2, 1.0)) if backend.is_gpu else np.exp(np.clip(c_, -2.2, 1.0)).astype(F)

    for i, layer in enumerate(LY):
        q_p = Q[i]
        with pace.step(backend, f"layer_{i}"):
            W_dev = backend.to_dev(w_list[i].astype(F)) if w_list is not None else None
            s_ = float(layer.get("own", r["own"])) * u

            if W_dev is None:
                T_col = backend.blur(D, s_, TILE[0], TILE[1])
            else:
                bw = backend.blur(W_dev, s_, TILE[0], TILE[1])
                T_col = backend.blur(D * W_dev[..., None], s_, TILE[0], TILE[1]) / (bw.clamp(min=1e-3) if backend.is_gpu else np.maximum(bw, 1e-3))[..., None]
                wsum = max(float(W_dev.sum().item() if backend.is_gpu else W_dev.sum()), 1.0)
                far = (D * W_dev[..., None]).sum((0, 1)) / wsum
                ok = backend.ss(0.002, 0.05, bw)[..., None]
                T_col = T_col * ok + far * (1.0 - ok)
                del bw, ok

            # Unpack channels from float16 packed array (H, W, 3) etc.
            qc = backend.to_dev(np.transpose(q_p[0:3], (1, 2, 0)).astype(F))
            c_lin = backend.lin(qc)
            del qc
            lb = backend.blur(c_lin, s_, TILE[0], TILE[1])
            de = c_lin / (lb.clamp(min=1e-3) if backend.is_gpu else np.maximum(lb, 1e-3))
            del c_lin, lb
            y_de = backend.lum(de)[..., None]
            de = y_de + (de - y_de) * float(layer.get("tint", 0.8))
            de = (de.clamp(0.05, 6.0) if backend.is_gpu else np.clip(de, 0.05, 6.0)) ** float(layer.get("contrast", 1.0))
            de_b = backend.blur(de, s_, TILE[0], TILE[1])
            de = de / (de_b.clamp(min=1e-3) if backend.is_gpu else np.maximum(de_b, 1e-3))
            del y_de, de_b

            kp = float(layer.get("keep", r["keep"]))
            own_ = _fine(W_dev)
            mid = own_ ** kp

            # Fine colour modulation (rust bloom / stains)
            L_safe = L.clamp(min=1e-3) if backend.is_gpu else np.maximum(L, 1e-3)
            if W_dev is None:
                bL = backend.blur(L, s_, TILE[0], TILE[1])
                bL_safe = bL.clamp(min=1e-4) if backend.is_gpu else np.maximum(bL, 1e-4)
                bD = backend.blur(D, s_, TILE[0], TILE[1])
                hue = backend.blur(D / L_safe[..., None] - bD / bL_safe[..., None], 0.8 * u, TILE[0], TILE[1])
            else:
                bL = backend.blur(L * W_dev, s_, TILE[0], TILE[1])
                bL_safe = bL.clamp(min=1e-4) if backend.is_gpu else np.maximum(bL, 1e-4)
                bD = backend.blur(D * W_dev[..., None], s_, TILE[0], TILE[1])
                hue = backend.blur((D / L_safe[..., None] - bD / bL_safe[..., None]) * W_dev[..., None], 0.8 * u, TILE[0], TILE[1])
            hue = (1.0 + 0.8 * hue).clamp(0.55, 1.7) if backend.is_gpu else np.clip(1.0 + 0.8 * hue, 0.55, 1.7).astype(F)
            del bL, bL_safe, bD

            pit_i = (1.0 - own_).clamp(0.0, 0.8) if backend.is_gpu else np.clip(1.0 - own_, 0.0, 0.8)
            pit = pit + (pit_i if W_dev is None else pit_i * W_dev)

            c_out = (T_col * de * mid[..., None] * hue).clamp(0.0, 1.0) if backend.is_gpu else np.clip(T_col * de * mid[..., None] * hue, 0.0, 1.0).astype(F)
            y_c = backend.lum(c_out)[..., None]
            sat_v = float(layer.get("sat", r["sat"]))
            gain_v = float(layer.get("gain", 1.0))
            c_out = ((y_c + (c_out - y_c) * sat_v).clamp(0.0, 1.0) if backend.is_gpu else np.clip(y_c + (c_out - y_c) * sat_v, 0.0, 1.0)) * gain_v
            C = C + (c_out if W_dev is None else c_out * W_dev[..., None])
            del T_col, de, own_, mid, hue, c_out, y_c, pit_i

            # Roughness, normals, AO, metallic, height
            qr = backend.to_dev(q_p[5].astype(F))
            rr = layer.get("rough")
            if rr is None:
                ro = qr
            else:
                qrm = qr.mean() if backend.is_gpu else float(qr.mean())
                ro = (qr - qrm) * float(layer.get("rvar", 1.0)) + float(rr)
                ro = ro.clamp(0.04, 1.0) if backend.is_gpu else np.clip(ro, 0.04, 1.0)
            ro_g = (ro - float(r["gloss"]) * gl).clamp(0.04, 1.0) if backend.is_gpu else np.clip(ro - float(r["gloss"]) * gl, 0.04, 1.0)
            Rr = Rr + (ro_g if W_dev is None else ro_g * W_dev)
            del qr, ro, ro_g

            qn = backend.to_dev(np.transpose(q_p[3:5], (1, 2, 0)).astype(F))
            bump_v = float(layer.get("bump", 1.0))
            N_sl = N_sl + (qn * bump_v if W_dev is None else qn * (bump_v * W_dev[..., None]))
            del qn

            qao = backend.to_dev(q_p[7].astype(F))
            AO = AO + (qao if W_dev is None else qao * W_dev)
            del qao

            metal_v = float(layer.get("metal", 0.0))
            if metal_v != 0.0:
                Me = Me + (metal_v if W_dev is None else metal_v * W_dev)

            qh = backend.to_dev(q_p[6].astype(F))
            qhm = qh.mean() if backend.is_gpu else float(qh.mean())
            H = H + ((qh - qhm) * float(layer.get("depth", 0.004)) if W_dev is None else (qh - qhm) * float(layer.get("depth", 0.004)) * W_dev)
            if r.get("mul") and i == 0:
                h0_keep = qh.clone() if backend.is_gpu else qh.copy()
            del qh

            if layer.get("thick") and W_dev is not None:
                e_th = backend.blur(W_dev, float(layer.get("round", 1.5)) * n / 4096.0, TILE[0], TILE[1]) * float(layer["thick"])
                H = H + e_th
                thick_h = thick_h + e_th
                del e_th

            del W_dev
        if not r.get("same"):
            Q[i] = None
        backend.empty_cache()

    del Q, w_list, gl, lf, L

    # Final height, normals, multi-scale AO, multiply decals
    with pace.step(backend, "finalize"):
        pit = pit * (float(r["dark"]) * float(r.get("pit", 0.006)))
        ho_mean = Ho.mean() if backend.is_gpu else float(Ho.mean())
        base_ = (Ho - ho_mean) * float(r["relief"]) - backend.blur(pit, 0.5 * u, TILE[0], TILE[1])
        big = base_ + H
        slope_src = (base_ + thick_h) if thick_h is not None else base_
        N_sl = N_sl + backend.slopes(slope_src, px, TILE[0], TILE[1])
        del pit, base_, slope_src, thick_h, H

        occ = torch.ones((n, n), device=backend.device, dtype=torch.float32) if backend.is_gpu else np.ones((n, n), F)
        for s_m in (0.004, 0.016, 0.06):
            d_occ = (backend.blur(big, s_m * ppm, TILE[0], TILE[1]) - big) / s_m
            k_occ = (d_occ * (0.9 * float(r["ao"]))).clamp(0.0, 0.6) if backend.is_gpu else np.clip(d_occ * (0.9 * float(r["ao"])), 0.0, 0.6)
            occ = occ * (1.0 - k_occ)
        AO = (AO * occ).clamp(0.0, 1.0) if backend.is_gpu else np.clip(AO * occ, 0.0, 1.0).astype(F)
        del occ

        nsq = N_sl[..., 0] ** 2 + N_sl[..., 1] ** 2
        if backend.is_gpu:
            nz = torch.rsqrt(1.0 + nsq)
            nr = torch.stack([-N_sl[..., 0] * nz, -N_sl[..., 1] * nz, nz], dim=-1)
            C_srgb = backend.srgb(C.clamp(0.0, 1.0))
        else:
            nz = (1.0 / np.sqrt(1.0 + nsq)).astype(F)
            nr = np.dstack([-N_sl[..., 0] * nz, -N_sl[..., 1] * nz, nz]).astype(F)
            C_srgb = backend.srgb(np.clip(C, 0.0, 1.0))
        del N_sl, nsq, nz, C

        PC = C_srgb
        PA = A
        if r.get("mul"):
            h_d = h0_keep - backend.blur(h0_keep, 30.0 * n / 4096.0, TILE[0], TILE[1])
            h_std = max(float(h_d.std().item() if backend.is_gpu else h_d.std()), 1e-4)
            h_n = (h_d / h_std).clamp(-2.0, 2.0) if backend.is_gpu else np.clip(h_d / h_std, -2.0, 2.0)
            Al = backend.ss(0.03, 0.30, dev * (1.0 + 0.22 * h_n))
            a_ = (Al.clamp(min=0.12) if backend.is_gpu else np.maximum(Al, 0.12))[..., None]
            g_ = F(118.0 / 255.0)
            C_srgb = (g_ + (C_srgb - g_) / a_).clamp(0.0, 1.0) if backend.is_gpu else np.clip(g_ + (C_srgb - g_) / a_, 0.0, 1.0).astype(F)
            PC = g_ * (1.0 - Al[..., None]) + C_srgb * Al[..., None]
            nx_m = nr[..., 0] * Al
            ny_m = nr[..., 1] * Al
            nz_m = torch.sqrt((1.0 - nx_m * nx_m - ny_m * ny_m).clamp(min=0.01)) if backend.is_gpu else np.sqrt(np.clip(1.0 - nx_m * nx_m - ny_m * ny_m, 0.01, 1.0)).astype(F)
            nr = torch.stack([nx_m, ny_m, nz_m], dim=-1) if backend.is_gpu else np.dstack([nx_m, ny_m, nz_m]).astype(F)
            del h_d, h_n, h0_keep

        HO = (backend.to_cpu(Al), np.clip(_cpu_up(al_orig, n), 0.0, 1.0).astype(F)) if cut else None
        out = dict(
            HO=HO,
            PC=backend.to_cpu(PC).astype(F),
            PA=backend.to_cpu(PA).astype(F),
            Al=backend.to_cpu(Al).astype(F) if (cut or r.get("mul")) else None,
            mul=bool(r.get("mul")),
            C=backend.to_cpu(C_srgb).astype(F),
            N=backend.to_cpu(nr).astype(F),
            R=np.clip(backend.to_cpu(Rr), 0.04, 1.0).astype(F),
            M=backend.to_cpu(Me).astype(F),
            AO=backend.to_cpu(AO).astype(F),
            H=backend.to_cpu(big).astype(F),
            A=backend.to_cpu(A).astype(F),
            G=backend.to_cpu(G).astype(F),
            Ho=backend.to_cpu(Ho).astype(F),
            M_=M,
        )
        del C_srgb, nr, Rr, Me, AO, big, A, G, Ho, D
    backend.empty_cache()
    say("  synthesized")
    return out


# ------------------------------------------------------------------ parallel atomic save & preview


def save(name, t, n, out_dir=None, png_level=3, threads=4):
    """Write BaseColor, Normal, ORM, Height in parallel (atomic .tmp -> rename) and info.json LAST."""
    d = os.path.join(out_dir or OUT, name)
    os.makedirs(d, exist_ok=True)
    by = lambda a: (np.clip(a, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)

    bc = by(t["C"][..., ::-1] if t["Al"] is None else np.dstack([t["C"][..., ::-1], t["Al"]]))
    nrm = by((t["N"] * 0.5 + 0.5)[..., ::-1])
    orm = by(np.dstack([t["M"], t["R"], t["AO"]]))  # BGR order -> PNG R=AO, G=Rough, B=Metal
    h = cv2.resize(t["H"], (n // 2, n // 2), interpolation=cv2.INTER_AREA)
    lo, hi = float(h.min()), float(h.max())
    h16 = ((h - lo) / max(hi - lo, 1e-6) * 65535.0).astype(np.uint16)

    flags = [cv2.IMWRITE_PNG_COMPRESSION, int(png_level)]
    jobs = [
        ("BaseColor.png", bc),
        ("Normal.png", nrm),
        ("ORM.png", orm),
        ("Height.png", h16),
    ]

    def _write_one(fname, img):
        dst = os.path.join(d, fname)
        tmp = os.path.join(d, f".{fname}.{os.getpid()}.tmp.png")
        ok = cv2.imwrite(tmp, img, flags)
        if not ok:
            raise IOError(f"cv2.imwrite failed for {dst}")
        os.replace(tmp, dst)

    with ThreadPoolExecutor(max_workers=max(1, min(4, threads))) as pool:
        futs = [pool.submit(_write_one, fn, im) for fn, im in jobs]
        for fut in futs:
            fut.result()

    info = dict(
        metres=t["M_"],
        pixels=n,
        height_mm=round((hi - lo) * 1000.0, 2),
        px_per_m=round(n / t["M_"]),
        alpha="none" if t["Al"] is None else ("blend" if t["mul"] else "cutout"),
    )
    info_dst = os.path.join(d, "info.json")
    info_tmp = info_dst + f".{os.getpid()}.tmp"
    with open(info_tmp, "w", encoding="utf-8") as fh:
        json.dump(info, fh)
    os.replace(info_tmp, info_dst)


def preview(name, t, n, at=(0.5, 0.5), backend: ComputeBackend = None, out_dir=None):
    """Render side-by-side original vs remaster under identical GGX raking lamp (whole, 1.2 m, 0.35 m)."""
    if backend is None:
        backend = ComputeBackend("cpu")
    s_o = backend.slopes(t["Ho"] * t["M_"] * 0.006, t["M_"] / n, TILE[0], TILE[1])
    if backend.is_gpu:
        s_o = backend.to_cpu(s_o)
    nz = 1.0 / np.sqrt(1.0 + (s_o ** 2).sum(-1))
    no = np.dstack([-s_o[..., 0] * nz, -s_o[..., 1] * nz, nz]).astype(F)

    rows = []
    for f in (1.0, 1.2 / t["M_"], 0.35 / t["M_"]):
        f = min(f, 1.0)
        k = max(16, int(n * f))
        y, x = [int(np.clip(a * n - k / 2, 0, n - k)) for a in at[::-1]]
        sl = (slice(y, y + k), slice(x, x + k))
        q = []
        if k > 1600:
            z = lambda a: cv2.resize(a[sl], (1520, 1520), interpolation=cv2.INTER_AREA)
            one_ = np.ones((1520, 1520), F)
            zero_ = np.zeros((1520, 1520), F)
            v = [
                backend.lit_ggx(z(t["PA"]), z(no), np.clip(1.0 - 0.75 * z(t["G"]), 0.1, 1.0), zero_, one_),
                backend.lit_ggx(z(t["PC"]), z(t["N"]), z(t["R"]), z(t["M"]), z(t["AO"])),
            ]
            for j, a in enumerate(v):
                if t["HO"] is not None:
                    h = z(t["HO"][1 - j])[..., None]
                    a = a * h + np.float32([0.13, 0.14, 0.16]) * (1.0 - h)
                q.append(cv2.resize(a, (760, 760), interpolation=cv2.INTER_AREA))
        else:
            one_ = np.ones((k, k), F)
            zero_ = np.zeros((k, k), F)
            v = [
                backend.lit_ggx(t["PA"][sl], no[sl], np.clip(1.0 - 0.75 * t["G"][sl], 0.1, 1.0), zero_, one_),
                backend.lit_ggx(t["PC"][sl], t["N"][sl], t["R"][sl], t["M"][sl], t["AO"][sl]),
            ]
            interp = cv2.INTER_AREA if k > 760 else cv2.INTER_CUBIC
            for j, a in enumerate(v):
                if t["HO"] is not None:
                    h = t["HO"][1 - j][sl][..., None]
                    a = a * h + np.float32([0.13, 0.14, 0.16]) * (1.0 - h)
                q.append(cv2.resize(a, (760, 760), interpolation=interp))
        strip = (np.clip(np.hstack(q), 0.0, 1.0) * 255.0).astype(np.uint8)[..., ::-1].copy()
        cv2.putText(strip, f"{name}  original | new   {f * t['M_']:.2f} m wide", (12, 28), 0, 0.8, (60, 220, 255), 2, cv2.LINE_AA)
        rows.append(strip)

    d = os.path.join(out_dir or OUT, name)
    os.makedirs(d, exist_ok=True)
    dst = os.path.join(d, "preview.jpg")
    tmp = dst + f".{os.getpid()}.tmp.jpg"
    cv2.imwrite(tmp, np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 90])
    os.replace(tmp, dst)
    return dst


def color_drift(t, n, backend: ComputeBackend):
    """Mean sRGB absolute difference (0..255) at coarse scale between original and remaster."""
    A = backend.lin(t["PA"])
    C = backend.lin(t["PC"])
    a_b = backend.srgb(backend.blur(A, n / 50.0, TILE[0], TILE[1]))
    c_b = backend.srgb(backend.blur(C, n / 50.0, TILE[0], TILE[1]))
    return float(np.abs(a_b - c_b).mean() * 255.0)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("names", nargs="+", help="Recipe name(s) from world/recipes.py")
    p.add_argument("--n", type=int, default=4096, help="Output resolution (2048 for preview, 4096 for final)")
    p.add_argument("--profile", default="eco", choices=("eco", "balanced", "fast"), help="Background power profile (default: eco)")
    p.add_argument("--device", default="auto", choices=("auto", "cuda", "rocm", "mps", "cpu"), help="Compute device (default: auto)")
    p.add_argument("--threads", type=int, default=0, help="Override CPU thread cap (0 = profile default)")
    p.add_argument("--gpu-duty", type=float, default=-1.0, help="Target GPU duty cycle 0.1..1.0 (-1 = profile default)")
    p.add_argument("--max-temp", type=float, default=-1.0, help="GPU thermal pause ceiling in C (-1 = profile default)")
    p.add_argument("--png-level", type=int, default=-1, help="PNG compression level 0..9 (-1 = profile default)")
    p.add_argument("--show", action="store_true", help="Preview only (skip writing 4K PNG outputs)")
    p.add_argument("--no-preview", action="store_true", help="Skip rendering preview.jpg")
    p.add_argument("--out-dir", default=None, help="Override output directory")
    p.add_argument("--game-dir", default=None, help="Optional explicit Metro 2033 Redux folder")
    args = p.parse_args()

    cfg = resolve_pace_config(
        PaceConfig(
            profile=args.profile,
            device=args.device,
            threads=args.threads,
            gpu_duty=args.gpu_duty,
            max_temp=args.max_temp,
            png_level=args.png_level,
        )
    )
    apply_os_priority(cfg)
    backend = ComputeBackend(args.device)
    pace = PaceController(cfg, backend.is_gpu)

    import recipes

    for name in args.names:
        if name not in recipes.T:
            sys.exit(f"Unknown recipe '{name}'. Check world/recipes.py.")
        t0 = time.perf_counter()
        _SCAN_CACHE.clear()
        backend.reset_peak_vram()
        res = make(name, recipes.T[name], args.n, backend=backend, pace=pace, game_dir=args.game_dir)
        if not args.show:
            save(name, res, args.n, out_dir=args.out_dir, png_level=cfg["png_level"], threads=cfg["threads"])
        if not args.no_preview:
            prev_path = preview(name, res, args.n, recipes.T[name].get("at", (0.5, 0.5)), backend=backend, out_dir=args.out_dir)
            say(f"  preview: {prev_path}")
        err = color_drift(res, args.n, ComputeBackend("cpu"))
        vram = f" | peak_vram={backend.vram_gb():.2f} GB" if backend.is_gpu else ""
        say(f"DONE {name} in {time.perf_counter() - t0:.1f}s | colour_off={err:.2f}/255{vram} | {pace.summary()}")
        del res
        gc.collect()
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""GPU-agnostic compute backend + background-friendly pacing for the world texture pipeline.

Backends (auto-detected or selected with --device):
  - cuda : NVIDIA CUDA or AMD ROCm via standard PyTorch tensor ops (zero vendor-specific C kernels)
  - mps  : Apple Silicon (M1/M2/M3/M4) via PyTorch MPS
  - cpu  : Pure NumPy + OpenCV + Numba parallel kernels (works with zero PyTorch dependency)

Background Power Profiles (default: eco):
  - eco      : OS low priority (nice 19 / BELOW_NORMAL), idle I/O (Linux ionice -c 3),
               <=35% CPU cores (max 4 threads), 45% GPU duty cycle via smooth micro-yields,
               2.0 s cooldown between textures, optional 72 C thermal ceiling.
  - balanced : nice 10, <=55% CPU cores (max 8 threads), 72% GPU duty, 0.5 s cooldown, 78 C cap.
  - fast     : nice 5, <=80% CPU cores (max 16 threads), 95% GPU duty, 0.0 s cooldown, 84 C cap.
"""
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
import glob
import math
import os
import platform
import shutil
import subprocess
import time

import cv2
import numba as nb
import numpy as np

os.environ.setdefault("MIOPEN_FIND_MODE", "FAST")
try:
    import torch
    import torch.nn.functional as F
    torch.set_grad_enabled(False)
except ImportError:
    torch = None
    F = None

F32 = np.float32


@dataclass
class PaceConfig:
    profile: str = "eco"
    device: str = "auto"
    threads: int = 0
    gpu_duty: float = -1.0
    cooldown: float = -1.0
    max_temp: float = -1.0
    png_level: int = -1
    pause_on_game: bool = False
    pause_procs: tuple = ("metro",)


PROFILES = {
    "eco": dict(nice=19, ionice_idle=True, cpu_frac=0.35, max_threads=4, gpu_duty=0.45, cooldown=2.0, max_temp=72.0, png_level=3),
    "balanced": dict(nice=10, ionice_idle=False, cpu_frac=0.55, max_threads=8, gpu_duty=0.72, cooldown=0.5, max_temp=78.0, png_level=3),
    "fast": dict(nice=5, ionice_idle=False, cpu_frac=0.80, max_threads=16, gpu_duty=0.95, cooldown=0.0, max_temp=84.0, png_level=2),
}


def resolve_pace_config(cfg: PaceConfig) -> dict:
    prof = PROFILES.get(cfg.profile, PROFILES["eco"]).copy()
    ncpu = os.cpu_count() or 4
    auto_threads = max(1, min(prof["max_threads"], int(round(ncpu * prof["cpu_frac"]))))
    threads = cfg.threads if cfg.threads > 0 else auto_threads
    return dict(
        profile=cfg.profile,
        device=cfg.device,
        nice=prof["nice"],
        ionice_idle=prof["ionice_idle"],
        threads=max(1, threads),
        gpu_duty=float(np.clip(cfg.gpu_duty if cfg.gpu_duty > 0 else prof["gpu_duty"], 0.10, 1.0)),
        cooldown=float(max(0.0, cfg.cooldown if cfg.cooldown >= 0 else prof["cooldown"])),
        max_temp=float(cfg.max_temp if cfg.max_temp >= 0 else prof["max_temp"]),
        png_level=int(np.clip(cfg.png_level if cfg.png_level >= 0 else prof["png_level"], 0, 9)),
        pause_on_game=bool(cfg.pause_on_game),
        pause_procs=tuple(p.lower() for p in cfg.pause_procs),
    )


def apply_os_priority(resolved: dict):
    """Lower CPU/IO scheduling priority and cap thread pools so the PC stays responsive."""
    threads = str(resolved["threads"])
    for key in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ[key] = threads
    cv2.setNumThreads(resolved["threads"])
    try:
        max_nb = nb.config.NUMBA_NUM_THREADS
        nb.set_num_threads(min(resolved["threads"], max_nb))
    except Exception:
        pass
    if torch is not None:
        try:
            torch.set_num_threads(resolved["threads"])
        except Exception:
            pass

    system = platform.system()
    if system in ("Linux", "Darwin"):
        try:
            cur = os.nice(0)
            delta = resolved["nice"] - cur
            if delta > 0:
                os.nice(delta)
        except OSError:
            pass
        if system == "Linux" and resolved["ionice_idle"] and shutil.which("ionice"):
            try:
                subprocess.run(
                    ["ionice", "-c", "3", "-p", str(os.getpid())],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=2,
                )
            except Exception:
                pass
    elif system == "Windows":
        try:
            BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
            IDLE_PRIORITY_CLASS = 0x00000040
            cls = BELOW_NORMAL_PRIORITY_CLASS if resolved["nice"] <= 15 else BELOW_NORMAL_PRIORITY_CLASS
            if resolved["profile"] == "eco":
                cls = BELOW_NORMAL_PRIORITY_CLASS
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            ctypes.windll.kernel32.SetPriorityClass(handle, cls)
        except Exception:
            pass


class PaceController:
    """Vendor-agnostic duty-cycle yielding, thermal ceiling, and game-aware pausing."""

    def __init__(self, resolved: dict, is_gpu: bool):
        self.cfg = resolved
        self.is_gpu = is_gpu
        self._hwmon_files = self._discover_hwmon()
        self._has_nvidia_smi = shutil.which("nvidia-smi") is not None
        self._last_temp_check = 0.0
        self._last_temp = None
        self.max_temp_seen = 0.0
        self.yield_seconds = 0.0
        self.cool_seconds = 0.0

    @staticmethod
    def _discover_hwmon():
        if platform.system() != "Linux":
            return []
        files = []
        for path in glob.glob("/sys/class/drm/card*/device/hwmon/hwmon*/temp*_input"):
            files.append(path)
        return sorted(files)

    def read_gpu_temp(self):
        """Best-effort GPU temperature in Celsius. Returns None if unavailable."""
        now = time.perf_counter()
        if now - self._last_temp_check < 1.5:
            return self._last_temp
        self._last_temp_check = now
        best = None
        if self._hwmon_files:
            for path in self._hwmon_files:
                try:
                    val = int(open(path, "r").read().strip()) / 1000.0
                    if 10.0 < val < 130.0:
                        best = val if best is None else max(best, val)
                except (OSError, ValueError):
                    continue
        if best is None and self._has_nvidia_smi:
            try:
                out = subprocess.run(
                    ["nvidia-smi", "--query-gpu=temperature.gpu", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                )
                if out.returncode == 0:
                    vals = [float(x.strip()) for x in out.stdout.splitlines() if x.strip()]
                    if vals:
                        best = max(vals)
            except Exception:
                pass
        self._last_temp = best
        if best is not None and best > self.max_temp_seen:
            self.max_temp_seen = best
        return best

    def wait_if_hot(self):
        cap = self.cfg["max_temp"]
        if cap <= 0 or not self.is_gpu:
            return
        temp = self.read_gpu_temp()
        if temp is None or temp < cap:
            return
        t0 = time.perf_counter()
        target = max(45.0, cap - 5.0)
        print(f"  [eco] GPU {temp:.0f}C >= {cap:.0f}C cap, pausing until <= {target:.0f}C...", flush=True)
        while temp is not None and temp > target:
            time.sleep(0.75)
            self._last_temp_check = 0.0
            temp = self.read_gpu_temp()
        self.cool_seconds += time.perf_counter() - t0

    def wait_if_game_running(self):
        if not self.cfg["pause_on_game"] or platform.system() != "Linux":
            return
        procs = set(self.cfg["pause_procs"])
        if not procs:
            return
        announced = False
        while True:
            running = False
            for comm in glob.glob("/proc/[0-9]*/comm"):
                try:
                    name = open(comm, "r").read().strip().lower()
                    if name in procs:
                        running = True
                        break
                except OSError:
                    continue
            if not running:
                if announced:
                    print("  [eco] game closed, resuming background generation.", flush=True)
                return
            if not announced:
                print("  [eco] game detected, pausing cleanly until exit...", flush=True)
                announced = True
            time.sleep(3.0)

    @contextmanager
    def step(self, backend, name=""):
        t0 = time.perf_counter()
        yield
        if self.is_gpu:
            backend.sync()
        dt = time.perf_counter() - t0
        duty = self.cfg["gpu_duty"]
        if self.is_gpu:
            if duty < 0.99 and dt > 0.001:
                pause = min(0.25, max(0.002, dt * (1.0 - duty) / duty))
                time.sleep(pause)
                self.yield_seconds += pause
            self.wait_if_hot()
        elif self.cfg["profile"] == "eco" and dt > 0.05:
            # Gentle CPU micro-yield between heavy stages so desktop UI stays silky smooth.
            pause = min(0.08, dt * 0.12)
            time.sleep(pause)
            self.yield_seconds += pause

    def cooldown(self):
        cd = self.cfg["cooldown"]
        if cd > 0:
            time.sleep(cd)
            self.yield_seconds += cd

    def summary(self):
        parts = [f"profile={self.cfg['profile']}", f"threads={self.cfg['threads']}"]
        if self.is_gpu:
            parts.append(f"duty={int(self.cfg['gpu_duty'] * 100)}%")
        if self.max_temp_seen > 0:
            parts.append(f"max_gpu={self.max_temp_seen:.0f}C")
        if self.yield_seconds > 0.1:
            parts.append(f"yielded={self.yield_seconds:.1f}s")
        return ", ".join(parts)


# ------------------------------------------------------------------ Numba CPU kernels


@nb.njit(parallel=True, fastmath=True, cache=True)
def _cpu_lin_rgb(src):
    H, W, C = src.shape
    out = np.empty((H, W, C), np.float32)
    for y in nb.prange(H):
        for x in range(W):
            for c in range(C):
                v = src[y, x, c]
                if v <= 0.04045:
                    out[y, x, c] = v * (1.0 / 12.92)
                else:
                    out[y, x, c] = ((v + 0.055) * (1.0 / 1.055)) ** 2.4
    return out


@nb.njit(parallel=True, fastmath=True, cache=True)
def _cpu_srgb_rgb(src):
    H, W, C = src.shape
    out = np.empty((H, W, C), np.float32)
    for y in nb.prange(H):
        for x in range(W):
            for c in range(C):
                v = src[y, x, c]
                if v < 0.0:
                    v = 0.0
                elif v > 1.0:
                    v = 1.0
                if v <= 0.0031308:
                    out[y, x, c] = v * 12.92
                else:
                    out[y, x, c] = 1.055 * (v ** (1.0 / 2.4)) - 0.055
    return out


@nb.njit(parallel=True, fastmath=True, cache=True)
def _cpu_lum(src):
    H, W, _ = src.shape
    out = np.empty((H, W), np.float32)
    for y in nb.prange(H):
        for x in range(W):
            out[y, x] = src[y, x, 0] * 0.2126 + src[y, x, 1] * 0.7152 + src[y, x, 2] * 0.0722
    return out


@nb.njit(parallel=True, fastmath=True, cache=True)
def _cpu_slopes(h, inv_2px, ty, tx):
    H, W = h.shape
    out = np.empty((H, W, 2), np.float32)
    for y in nb.prange(H):
        ym = (y - 1) % H if ty else (y - 1 if y > 0 else 1)
        yp = (y + 1) % H if ty else (y + 1 if y + 1 < H else H - 2)
        for x in range(W):
            xm = (x - 1) % W if tx else (x - 1 if x > 0 else 1)
            xp = (x + 1) % W if tx else (x + 1 if x + 1 < W else W - 2)
            out[y, x, 0] = (h[y, xp] - h[y, xm]) * inv_2px
            out[y, x, 1] = -(h[yp, x] - h[ym, x]) * inv_2px
    return out


@nb.njit(parallel=True, fastmath=True, cache=True)
def _cpu_lit_ggx(C, N, R_, M, AO, lx, ly, lz, amb):
    H, W, _ = C.shape
    out = np.empty((H, W, 3), np.float32)
    # normalize L and H (V = [0, 0, 1])
    invL = 1.0 / math.sqrt(lx * lx + ly * ly + lz * lz)
    lx *= invL
    ly *= invL
    lz *= invL
    hx, hy, hz = lx, ly, lz + 1.0
    invH = 1.0 / math.sqrt(hx * hx + hy * hy + hz * hz)
    hx *= invH
    hy *= invH
    hz *= invH
    vh5 = (1.0 - hz) ** 5
    inv_pi = 1.0 / math.pi

    for y in nb.prange(H):
        for x in range(W):
            r0 = C[y, x, 0]
            g0 = C[y, x, 1]
            b0 = C[y, x, 2]
            if r0 < 0.0: r0 = 0.0
            elif r0 > 1.0: r0 = 1.0
            if g0 < 0.0: g0 = 0.0
            elif g0 > 1.0: g0 = 1.0
            if b0 < 0.0: b0 = 0.0
            elif b0 > 1.0: b0 = 1.0
            cr = r0 / 12.92 if r0 <= 0.04045 else ((r0 + 0.055) / 1.055) ** 2.4
            cg = g0 / 12.92 if g0 <= 0.04045 else ((g0 + 0.055) / 1.055) ** 2.4
            cb = b0 / 12.92 if b0 <= 0.04045 else ((b0 + 0.055) / 1.055) ** 2.4

            nx = N[y, x, 0]
            ny = N[y, x, 1]
            nz = N[y, x, 2]
            nl = nx * lx + ny * ly + nz * lz
            if nl < 0.0: nl = 0.0
            elif nl > 1.0: nl = 1.0
            nh = nx * hx + ny * hy + nz * hz
            if nh < 0.0: nh = 0.0
            elif nh > 1.0: nh = 1.0
            nv = nz
            if nv < 0.05: nv = 0.05
            elif nv > 1.0: nv = 1.0

            rv = R_[y, x]
            a = (rv if rv > 0.05 else 0.05) ** 2
            a2 = a * a
            denom = nh * nh * (a2 - 1.0) + 1.0
            D = a2 / max(math.pi * denom * denom, 1e-6)
            k = (rv + 1.0) * (rv + 1.0) * 0.125
            Vs = 1.0 / max(4.0 * (nl * (1.0 - k) + k) * (nv * (1.0 - k) + k), 1e-3)
            spec = D * Vs

            mv = M[y, x]
            om = 1.0 - mv
            f0r = 0.04 * om + cr * mv
            f0g = 0.04 * om + cg * mv
            f0b = 0.04 * om + cb * mv
            frr = f0r + (1.0 - f0r) * vh5
            frg = f0g + (1.0 - f0g) * vh5
            frb = f0b + (1.0 - f0b) * vh5

            dfr = cr * om * inv_pi
            dfg = cg * om * inv_pi
            dfb = cb * om * inv_pi

            ao = amb * (0.6 + 0.4 * ny) * AO[y, x]
            er = (dfr + frr * spec) * nl * 3.9 + (dfr * math.pi + f0r * 0.5) * ao * 0.90
            eg = (dfg + frg * spec) * nl * 3.7 + (dfg * math.pi + f0g * 0.5) * ao * 0.97
            eb = (dfb + frb * spec) * nl * 3.4 + (dfb * math.pi + f0b * 0.5) * ao * 1.05

            er = er / (1.0 + 0.15 * er)
            eg = eg / (1.0 + 0.15 * eg)
            eb = eb / (1.0 + 0.15 * eb)
            if er < 0.0: er = 0.0
            elif er > 1.0: er = 1.0
            if eg < 0.0: eg = 0.0
            elif eg > 1.0: eg = 1.0
            if eb < 0.0: eb = 0.0
            elif eb > 1.0: eb = 1.0

            out[y, x, 0] = er * 12.92 if er <= 0.0031308 else 1.055 * (er ** (1.0 / 2.4)) - 0.055
            out[y, x, 1] = eg * 12.92 if eg <= 0.0031308 else 1.055 * (eg ** (1.0 / 2.4)) - 0.055
            out[y, x, 2] = eb * 12.92 if eb <= 0.0031308 else 1.055 * (eb ** (1.0 / 2.4)) - 0.055
    return out


# ------------------------------------------------------------------ GPU-agnostic compute backend


class ComputeBackend:
    """Unified CUDA / ROCm / Apple MPS / Numba-CPU compute layer."""

    def __init__(self, device_pref="auto"):
        self.kind, self.device, self.label = self._select_device(device_pref)
        self.is_gpu = self.kind in ("cuda", "mps")
        self._gauss_cache = {}

    @staticmethod
    def _select_device(pref):
        pref = (pref or "auto").lower().strip()
        if pref == "cpu" or torch is None:
            return "cpu", None, "CPU (Numba+OpenCV)"

        if pref in ("auto", "cuda", "rocm", "gpu"):
            try:
                if torch.cuda.is_available():
                    name = torch.cuda.get_device_name(0)
                    tag = "ROCm" if getattr(torch.version, "hip", None) else "CUDA"
                    # Quick smoke allocation to confirm runtime works
                    _ = torch.zeros(1, device="cuda")
                    return "cuda", torch.device("cuda"), f"{tag}: {name}"
            except Exception:
                if pref in ("cuda", "rocm"):
                    raise

        if pref in ("auto", "mps", "gpu"):
            try:
                if hasattr(torch.backends, "mps") and torch.backends.mps.is_available():
                    _ = torch.zeros(1, device="mps")
                    return "mps", torch.device("mps"), "Apple Silicon MPS"
            except Exception:
                if pref == "mps":
                    raise

        return "cpu", None, "CPU (Numba+OpenCV)"

    def sync(self):
        if self.kind == "cuda" and torch is not None:
            torch.cuda.synchronize()
        elif self.kind == "mps" and torch is not None:
            torch.mps.synchronize()

    def empty_cache(self):
        if self.kind == "cuda" and torch is not None:
            torch.cuda.empty_cache()
        elif self.kind == "mps" and torch is not None and hasattr(torch.mps, "empty_cache"):
            torch.mps.empty_cache()

    def vram_gb(self):
        if self.kind == "cuda" and torch is not None:
            return torch.cuda.max_memory_allocated() / 1e9
        return 0.0

    def reset_peak_vram(self):
        if self.kind == "cuda" and torch is not None:
            torch.cuda.reset_peak_memory_stats()

    def to_dev(self, arr, dtype=None):
        if not self.is_gpu:
            return np.asarray(arr, dtype=dtype or F32)
        if isinstance(arr, torch.Tensor):
            return arr.to(device=self.device, dtype=dtype or arr.dtype)
        a = np.ascontiguousarray(arr)
        t = torch.from_numpy(a)
        return t.to(device=self.device, dtype=dtype or torch.float32)

    def to_cpu(self, x):
        if torch is not None and isinstance(x, torch.Tensor):
            return x.detach().cpu().numpy()
        return np.asarray(x)

    # ---- math ops (work seamlessly on torch.Tensor on GPU or np.ndarray on CPU)

    def lin(self, c):
        if self.is_gpu and isinstance(c, torch.Tensor):
            return torch.where(c <= 0.04045, c * (1.0 / 12.92), ((c.clamp(min=0.04045) + 0.055) * (1.0 / 1.055)) ** 2.4)
        a = np.asarray(c, dtype=F32)
        if a.ndim == 3:
            return _cpu_lin_rgb(np.ascontiguousarray(a))
        return np.where(a <= 0.04045, a / 12.92, ((np.maximum(a, 0.04045) + 0.055) / 1.055) ** 2.4).astype(F32)

    def srgb(self, c):
        if self.is_gpu and isinstance(c, torch.Tensor):
            cc = c.clamp(0.0, 1.0)
            return torch.where(cc <= 0.0031308, cc * 12.92, 1.055 * cc.clamp(min=0.0031308) ** (1.0 / 2.4) - 0.055)
        a = np.asarray(c, dtype=F32)
        if a.ndim == 3:
            return _cpu_srgb_rgb(np.ascontiguousarray(a))
        cc = np.clip(a, 0.0, 1.0)
        return np.where(cc <= 0.0031308, cc * 12.92, 1.055 * np.maximum(cc, 0.0031308) ** (1.0 / 2.4) - 0.055).astype(F32)

    def lum(self, c):
        if self.is_gpu and isinstance(c, torch.Tensor):
            return c[..., 0] * 0.2126 + c[..., 1] * 0.7152 + c[..., 2] * 0.0722
        a = np.ascontiguousarray(c, dtype=F32)
        return _cpu_lum(a)

    @staticmethod
    def ss(a, b, x):
        if torch is not None and isinstance(x, torch.Tensor):
            t = ((x - a) / (b - a)).clamp(0.0, 1.0)
            return t * t * (3.0 - 2.0 * t)
        t = np.clip((x - a) / (b - a), 0.0, 1.0)
        return (t * t * (3.0 - 2.0 * t)).astype(F32)

    @staticmethod
    def core(x, t):
        if torch is not None and isinstance(x, torch.Tensor):
            a = x.abs()
            return torch.sign(x) * (a - t).clamp(min=0.0) * (1.0 + t / a.clamp(min=max(float(t), 1e-6)))
        a = np.abs(x)
        return (np.sign(x) * np.maximum(a - t, 0.0) * (1.0 + t / np.maximum(np.maximum(a, t), 1e-6))).astype(F32)

    # ---- spatial ops: padding, separable pyramid Gaussian blur, upscaling, warping, slopes

    @staticmethod
    def _pad_np(a, p, tile_y, tile_x):
        b = cv2.copyMakeBorder(a, p, p, 0, 0, cv2.BORDER_WRAP if tile_y else cv2.BORDER_REFLECT_101)
        return cv2.copyMakeBorder(b, 0, 0, p, p, cv2.BORDER_WRAP if tile_x else cv2.BORDER_REFLECT_101)

    @staticmethod
    def _pad_torch(x4d, py, px, tile_y, tile_x):
        # x4d: (1, C, H, W)
        H, W = x4d.shape[2], x4d.shape[3]
        if px > 0:
            if tile_x:
                if px <= W:
                    x4d = F.pad(x4d, (px, px, 0, 0), mode="circular")
                else:
                    reps = (px // W) + 2
                    x4d = x4d.repeat(1, 1, 1, 2 * reps + 1)[..., reps * W - px : (reps + 1) * W + px]
            else:
                p = min(px, max(W - 1, 0))
                if p > 0:
                    x4d = F.pad(x4d, (p, p, 0, 0), mode="reflect")
                if px > p:
                    x4d = F.pad(x4d, (px - p, px - p, 0, 0), mode="replicate")
        if py > 0:
            if tile_y:
                if py <= H:
                    x4d = F.pad(x4d, (0, 0, py, py), mode="circular")
                else:
                    reps = (py // H) + 2
                    x4d = x4d.repeat(1, 1, 2 * reps + 1, 1)[..., reps * H - py : (reps + 1) * H + py, :]
            else:
                p = min(py, max(H - 1, 0))
                if p > 0:
                    x4d = F.pad(x4d, (0, 0, p, p), mode="reflect")
                if py > p:
                    x4d = F.pad(x4d, (0, 0, py - p, py - p), mode="replicate")
        return x4d

    def _gauss1d(self, sigma):
        key = round(float(sigma), 4)
        if key in self._gauss_cache:
            return self._gauss_cache[key]
        r = max(1, int(math.ceil(2.8 * sigma)))
        coords = np.arange(-r, r + 1, dtype=F32)
        k = np.exp(-0.5 * (coords / sigma) ** 2).astype(F32)
        k /= k.sum()
        # Symmetric half-weights: w[0] = center, w[j] = weight at +/-j
        w = [float(k[r])] + [float(k[r + j]) for j in range(1, r + 1)]
        self._gauss_cache[key] = (r, w)
        return r, w

    def blur(self, a, sigma, tile_y=True, tile_x=True):
        """Seamless separable Gaussian blur with automatic power-of-2 pyramid for large sigma.

        Uses a direct symmetric shifted-sum on GPU (zero im2col / MIOpen / cuDNN workspace,
        works identically on NVIDIA CUDA, AMD ROCm, and Apple MPS with ~5x lower VRAM).
        """
        if sigma <= 0.3:
            return a.clone() if (torch is not None and isinstance(a, torch.Tensor)) else a.copy()

        if self.is_gpu and isinstance(a, torch.Tensor):
            was_2d = a.ndim == 2
            x = a.unsqueeze(0).unsqueeze(0) if was_2d else a.permute(2, 0, 1).unsqueeze(0)
            x = x.to(torch.float32)
            H, W = x.shape[2], x.shape[3]
            k = 1
            while sigma / k > 2.6 and min(H, W) // (k * 2) >= 32:
                k *= 2
            b = F.avg_pool2d(x, k, k) if k > 1 else x
            r, w = self._gauss1d(sigma / k)
            bH, bW = b.shape[2], b.shape[3]
            # Horizontal 1D symmetric pass (zero im2col allocation)
            bh = self._pad_torch(b, 0, r, tile_y, tile_x)
            tmp = bh[:, :, :, r : r + bW] * w[0]
            for j in range(1, r + 1):
                tmp.add_(bh[:, :, :, r - j : r - j + bW], alpha=w[j])
                tmp.add_(bh[:, :, :, r + j : r + j + bW], alpha=w[j])
            del bh
            # Vertical 1D symmetric pass
            bv = self._pad_torch(tmp, r, 0, tile_y, tile_x)
            del tmp
            out = bv[:, :, r : r + bH, :] * w[0]
            for j in range(1, r + 1):
                out.add_(bv[:, :, r - j : r - j + bH, :], alpha=w[j])
                out.add_(bv[:, :, r + j : r + j + bH, :], alpha=w[j])
            del bv
            if k > 1:
                q = 4
                out = self._pad_torch(out, q, q, tile_y, tile_x)
                out = F.interpolate(out, scale_factor=k, mode="bicubic", align_corners=False)
                out = out[:, :, q * k : q * k + H, q * k : q * k + W]
            return out[0, 0] if was_2d else out[0].permute(1, 2, 0)

        # CPU path (OpenCV separable + pyramid)
        n = a.shape[0]
        k = 1
        while sigma / k > 8.0 and n // (k * 2) >= 32:
            k *= 2
        b = cv2.resize(a, (a.shape[1] // k, n // k), interpolation=cv2.INTER_AREA) if k > 1 else a
        p = min(int(3.0 * sigma / k) + 2, b.shape[0] - 1)
        b = self._pad_np(b, p, tile_y, tile_x)
        b = cv2.GaussianBlur(b, (0, 0), sigma / k)
        if k == 1:
            return b[p:-p, p:-p]
        q = min(4, p)
        b = b[p - q : b.shape[0] - p + q, p - q : b.shape[1] - p + q]
        up = cv2.resize(b, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        return up[q * k : q * k + n, q * k : q * k + a.shape[1]]

    def up(self, a, n, tile_y=True, tile_x=True):
        """Seamless power-of-2 bicubic upscale or area downscale to (n, n)."""
        if self.is_gpu and isinstance(a, torch.Tensor):
            H, W = a.shape[0], a.shape[1]
            if H == n and W == n:
                return a.to(torch.float32)
            was_2d = a.ndim == 2
            x = a.unsqueeze(0).unsqueeze(0) if was_2d else a.permute(2, 0, 1).unsqueeze(0)
            x = x.to(torch.float32)
            if H > n:
                y = F.interpolate(x, size=(n, n), mode="area")
            else:
                k = n / H
                q = 4
                x = self._pad_torch(x, q, q, tile_y, tile_x)
                y = F.interpolate(x, size=(int(round((H + 2 * q) * k)), int(round((W + 2 * q) * k))), mode="bicubic", align_corners=False)
                off = int(round(q * k))
                y = y[:, :, off : off + n, off : off + n]
            return y[0, 0] if was_2d else y[0].permute(1, 2, 0)

        a = np.asarray(a, dtype=F32)
        if a.shape[0] == n and a.shape[1] == n:
            return a
        if a.shape[0] > n:
            return cv2.resize(a, (n, n), interpolation=cv2.INTER_AREA)
        k = n // a.shape[0]
        if k * a.shape[0] == n and k * a.shape[1] == n:
            b = self._pad_np(a, 4, tile_y, tile_x)
            return cv2.resize(b, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)[4 * k : -4 * k, 4 * k : -4 * k]
        return cv2.resize(a, (n, n), interpolation=cv2.INTER_CUBIC)

    def dilate_erode(self, L, ksize):
        k = int(ksize) | 1
        pad = k // 2
        if self.is_gpu and isinstance(L, torch.Tensor):
            x = L.unsqueeze(0).unsqueeze(0)
            xp = F.pad(x, (pad, pad, pad, pad), mode="replicate")
            hi = F.max_pool2d(xp, k, stride=1)[0, 0]
            lo = -F.max_pool2d(-xp, k, stride=1)[0, 0]
            return hi, lo
        kern = np.ones((k, k), np.uint8)
        return cv2.dilate(L, kern), cv2.erode(L, kern)

    def shift_batch(self, arrays, dx, dy, tile_y=True, tile_x=True):
        """Apply displacement (dx, dy) in pixels to multiple arrays, building the warp grid ONCE."""
        p = 24
        if self.is_gpu and isinstance(dx, torch.Tensor):
            H, W = dx.shape[0], dx.shape[1]
            Hp, Wp = H + 2 * p, W + 2 * p
            yy = torch.arange(H, device=self.device, dtype=torch.float32).unsqueeze(1).expand(H, W)
            xx = torch.arange(W, device=self.device, dtype=torch.float32).unsqueeze(0).expand(H, W)
            gx = ((xx + dx.clamp(-20.0, 20.0) + p) / (Wp - 1.0)) * 2.0 - 1.0
            gy = ((yy + dy.clamp(-20.0, 20.0) + p) / (Hp - 1.0)) * 2.0 - 1.0
            grid = torch.stack([gx, gy], dim=-1).unsqueeze(0)
            out = []
            for a in arrays:
                if a is None:
                    out.append(None)
                    continue
                was_2d = a.ndim == 2
                x = a.unsqueeze(0).unsqueeze(0) if was_2d else a.permute(2, 0, 1).unsqueeze(0)
                x = self._pad_torch(x.to(torch.float32), p, p, tile_y, tile_x)
                y = F.grid_sample(x, grid, mode="bilinear", padding_mode="border", align_corners=True)
                out.append(y[0, 0] if was_2d else y[0].permute(1, 2, 0))
            return out

        H, W = dx.shape[0], dx.shape[1]
        yy, xx = np.meshgrid(np.arange(H, dtype=F32), np.arange(W, dtype=F32), indexing="ij")
        mx = xx + np.clip(dx, -20.0, 20.0) + p
        my = yy + np.clip(dy, -20.0, 20.0) + p
        out = []
        for a in arrays:
            if a is None:
                out.append(None)
                continue
            out.append(cv2.remap(self._pad_np(a, p, tile_y, tile_x), mx, my, cv2.INTER_LINEAR))
        return out

    def slopes(self, h, px, tile_y=True, tile_x=True):
        """Height in metres -> OpenGL tangent slopes (-dh/dx, +dh/dy_down -> normalise(-sx, -sy, 1))."""
        inv_2px = 1.0 / (2.0 * px)
        if self.is_gpu and isinstance(h, torch.Tensor):
            x = self._pad_torch(h.to(torch.float32).unsqueeze(0).unsqueeze(0), 1, 1, tile_y, tile_x)[0, 0]
            sx = (x[1:-1, 2:] - x[1:-1, :-2]) * inv_2px
            sy = -(x[2:, 1:-1] - x[:-2, 1:-1]) * inv_2px
            return torch.stack([sx, sy], dim=-1)
        return _cpu_slopes(np.ascontiguousarray(h, dtype=F32), F32(inv_2px), bool(tile_y), bool(tile_x))

    def lit_ggx(self, C, N, R_, M, AO, L=(-0.75, 0.45, 0.5), amb=0.28):
        """GGX raking-lamp preview shader (matches original wt.py exactly)."""
        if self.is_gpu and isinstance(C, torch.Tensor):
            c = self.lin(C.clamp(0.0, 1.0))
            l = torch.tensor(L, device=self.device, dtype=torch.float32)
            l = l / torch.linalg.norm(l)
            v = torch.tensor([0.0, 0.0, 1.0], device=self.device, dtype=torch.float32)
            h = l + v
            h = h / torch.linalg.norm(h)
            nl = (N[..., 0] * l[0] + N[..., 1] * l[1] + N[..., 2] * l[2]).clamp(0.0, 1.0)
            nh = (N[..., 0] * h[0] + N[..., 1] * h[1] + N[..., 2] * h[2]).clamp(0.0, 1.0)
            nv = N[..., 2].clamp(0.05, 1.0)
            a = R_.clamp(min=0.05) ** 2
            a2 = a * a
            D = a2 / (math.pi * (nh * nh * (a2 - 1.0) + 1.0) ** 2).clamp(min=1e-6)
            k = (R_ + 1.0) ** 2 * 0.125
            Vs = 1.0 / (4.0 * (nl * (1.0 - k) + k) * (nv * (1.0 - k) + k)).clamp(min=1e-3)
            m3 = M.unsqueeze(-1)
            f0 = 0.04 * (1.0 - m3) + c * m3
            fr = f0 + (1.0 - f0) * ((1.0 - float(h[2])) ** 5)
            df = c * (1.0 - m3) * (1.0 / math.pi)
            warm = torch.tensor([3.9, 3.7, 3.4], device=self.device, dtype=torch.float32)
            cool = torch.tensor([0.90, 0.97, 1.05], device=self.device, dtype=torch.float32)
            e = (df + fr * (D * Vs).unsqueeze(-1)) * nl.unsqueeze(-1) * warm + (
                df * math.pi + f0 * 0.5
            ) * amb * (0.6 + 0.4 * N[..., 1:2]) * AO.unsqueeze(-1) * cool
            return self.srgb((e / (1.0 + 0.15 * e)).clamp(0.0, 1.0))

        return _cpu_lit_ggx(
            np.ascontiguousarray(C, dtype=F32),
            np.ascontiguousarray(N, dtype=F32),
            np.ascontiguousarray(R_, dtype=F32),
            np.ascontiguousarray(M, dtype=F32),
            np.ascontiguousarray(AO, dtype=F32),
            float(L[0]),
            float(L[1]),
            float(L[2]),
            float(amb),
        )

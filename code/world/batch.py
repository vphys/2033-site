#!/usr/bin/env python3
"""Background-friendly batch runner for 4K world PBR texture generation.

Defaults to --profile eco (low OS priority, idle disk I/O, capped threads, 45% GPU duty
cycle, 2 s cooldown, thermal ceiling) so you can leave it running quietly while working,
browsing, or watching video.

Usage:
    python3 world/batch.py --resume                        # Eco background run (all unfinished recipes)
    python3 world/batch.py --profile balanced --resume     # Faster when lightly using the PC
    python3 world/batch.py --profile fast --resume         # Overnight dedicated run
    python3 world/batch.py --n 2048 --show concrete_big_d6 # Fast 2K preview only
    python3 world/batch.py --shard 0/2 --resume            # Split across 2 machines
"""
import argparse
import gc
import os
import resource
import signal
import sys
import time
import traceback

WORLD_DIR = os.path.dirname(os.path.abspath(__file__))
if WORLD_DIR not in sys.path:
    sys.path.insert(0, WORLD_DIR)

from backend import ComputeBackend, PaceConfig, PaceController, apply_os_priority, resolve_pace_config
import recipes
import wt

_STOP_REQUESTED = False


def _handle_stop(signum, frame):
    global _STOP_REQUESTED
    _STOP_REQUESTED = True
    print("\n[batch] Stop requested — finishing current texture cleanly before exiting...", flush=True)


def _peak_rss_gb():
    try:
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux reports KB, macOS reports bytes
        return rss / (1e9 if sys.platform == "darwin" else 1e6)
    except Exception:
        return 0.0


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("names", nargs="*", help="Specific recipe names (default: all recipes in world/recipes.py)")
    p.add_argument("--n", type=int, default=4096, help="Output resolution (default: 4096; 2048 for previews)")
    p.add_argument("--profile", default="eco", choices=("eco", "balanced", "fast"), help="Power profile (default: eco)")
    p.add_argument("--device", default="auto", choices=("auto", "cuda", "rocm", "mps", "cpu"), help="Compute device (default: auto)")
    p.add_argument("--threads", type=int, default=0, help="Override CPU thread limit (0 = profile default)")
    p.add_argument("--gpu-duty", type=float, default=-1.0, help="Target GPU duty cycle 0.1..1.0 (-1 = profile default)")
    p.add_argument("--cooldown", type=float, default=-1.0, help="Cooldown seconds between textures (-1 = profile default)")
    p.add_argument("--max-temp", type=float, default=-1.0, help="GPU thermal ceiling in C (-1 = profile default)")
    p.add_argument("--png-level", type=int, default=-1, help="PNG compression 0..9 (-1 = profile default)")
    p.add_argument("--pause-on-game", action="store_true", help="Pause automatically while Metro is running (Linux)")
    p.add_argument("--resume", action="store_true", help="Skip textures that already have a valid info.json")
    p.add_argument("--show", action="store_true", help="Preview only (skip writing 4K PNGs)")
    p.add_argument("--shard", default="0/1", help="Shard slice A/B (e.g. 0/2 or 1/2) to split work")
    p.add_argument("--out-dir", default=None, help="Override output directory")
    p.add_argument("--game-dir", default=None, help="Optional explicit Metro 2033 Redux folder")
    args = p.parse_args()

    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    cfg = resolve_pace_config(
        PaceConfig(
            profile=args.profile,
            device=args.device,
            threads=args.threads,
            gpu_duty=args.gpu_duty,
            cooldown=args.cooldown,
            max_temp=args.max_temp,
            png_level=args.png_level,
            pause_on_game=args.pause_on_game,
        )
    )
    apply_os_priority(cfg)
    backend = ComputeBackend(args.device)
    pace = PaceController(cfg, backend.is_gpu)
    out_dir = args.out_dir or wt.OUT

    shard_idx, shard_total = map(int, args.shard.split("/"))
    all_names = list(args.names) if args.names else list(recipes.T)
    selected = all_names[shard_idx::shard_total]

    todo = []
    skipped = 0
    for name in selected:
        if name not in recipes.T:
            print(f"[batch] WARNING: unknown recipe '{name}', skipping", flush=True)
            continue
        info_p = os.path.join(out_dir, name, "info.json")
        if args.resume and not args.show and os.path.isfile(info_p) and os.path.getsize(info_p) > 0:
            skipped += 1
            continue
        todo.append(name)

    print(
        f"[batch] device={backend.label} | {pace.summary()} | n={args.n} | "
        f"{len(todo)} to build ({skipped} already finished)",
        flush=True,
    )

    done = 0
    failed = 0
    times = []
    cpu_eval = ComputeBackend("cpu")

    for idx, name in enumerate(todo, 1):
        if _STOP_REQUESTED:
            break
        pace.wait_if_game_running()
        pace.wait_if_hot()
        t0 = time.perf_counter()
        try:
            wt._SCAN_CACHE.clear()
            backend.reset_peak_vram()
            res = wt.make(name, recipes.T[name], args.n, backend=backend, pace=pace, game_dir=args.game_dir)
            if not args.show:
                wt.save(name, res, args.n, out_dir=out_dir, png_level=cfg["png_level"], threads=cfg["threads"])
            wt.preview(name, res, args.n, recipes.T[name].get("at", (0.5, 0.5)), backend=backend, out_dir=out_dir)
            err = wt.color_drift(res, args.n, cpu_eval)
            dt = time.perf_counter() - t0
            times.append(dt)
            done += 1
            eta_min = (sum(times[-10:]) / len(times[-10:])) * (len(todo) - idx) / 60.0
            vram = f" vram={backend.vram_gb():.2f}GB" if backend.is_gpu else ""
            print(
                f"[{idx}/{len(todo)}] DONE {name} {dt:.1f}s | off={err:.2f}/255 | "
                f"ram={_peak_rss_gb():.2f}GB{vram} | eta={eta_min:.1f}m",
                flush=True,
            )
            del res
        except Exception:
            failed += 1
            print(f"[{idx}/{len(todo)}] FAILED {name}:\n{traceback.format_exc()[-800:]}", flush=True)
        gc.collect()
        backend.empty_cache()
        if idx < len(todo) and not _STOP_REQUESTED:
            pace.cooldown()

    print(f"[batch] finished: {done} built, {skipped} skipped, {failed} failed ({pace.summary()})", flush=True)
    return 1 if failed > 0 else 0


if __name__ == "__main__":
    sys.exit(main())

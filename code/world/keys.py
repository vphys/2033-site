#!/usr/bin/env python3
"""Analyze original Metro 2033 Redux world textures to help author recipes.

Prints resolution, tiling status (Y/n up-down & left-right), cutout alpha share,
average gloss, and top 3 dominant sRGB key colors (via k-means in CIE LAB).

Usage:
    python3 world/keys.py concrete/concrete_beton_floor bricks/bricks_kirpic_1
    python3 world/keys.py --list world/list.txt
"""
import argparse
import os
import sys

import cv2
import numpy as np

WORLD_DIR = os.path.dirname(os.path.abspath(__file__))
if WORLD_DIR not in sys.path:
    sys.path.insert(0, WORLD_DIR)

import wt


def analyze_one(tex):
    o = wt.original(tex)
    n = 256
    wt.TILE[:] = [True, True]
    A, G, _ = wt.ingame(o, n)
    base = o["base"]
    b = wt._cpu_up(base, n) if base.shape[0] >= n else base.astype(np.float32)
    a = b[..., 3] / 255.0
    lab = cv2.cvtColor(A, cv2.COLOR_RGB2LAB).reshape(-1, 3)
    mask = (a.reshape(-1) > 0.5) if a.min() < 0.4 else np.ones(len(lab), bool)
    if mask.sum() < 50:
        print(f"{tex}: empty alpha")
        return
    cv2.setRNGSeed(1)
    _, labels, centers = cv2.kmeans(
        lab[mask], 3, None, (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 30, 0.1), 2, cv2.KMEANS_PP_CENTERS
    )
    shares = np.bincount(labels[:, 0], minlength=3) / mask.sum()
    rgb = (cv2.cvtColor(centers[None].astype(np.float32), cv2.COLOR_LAB2RGB)[0] * 255.0).round().astype(int)
    order = np.argsort(-shares)
    tile_flags = wt.tiles(base)
    tile_str = "tile" if all(tile_flags) else f"{'Y' if tile_flags[0] else 'n'}{'Y' if tile_flags[1] else 'n'}"
    alpha_str = f" a={(a > 0.5).mean():.2f}" if a.min() < 0.4 else ""
    colors = " ".join(f"{int(shares[i] * 100)}%({rgb[i][0]},{rgb[i][1]},{rgb[i][2]})" for i in order)
    print(f"{tex:40s} {base.shape[0]:4d}px {tile_str:4s}{alpha_str} g={G.mean():.2f}  {colors}")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("textures", nargs="*", help="Texture paths (e.g. concrete/concrete_beton_floor)")
    p.add_argument("--list", dest="list_file", help="Read texture paths from a text file")
    args = p.parse_args()

    targets = list(args.textures)
    if args.list_file:
        targets.extend(open(args.list_file, "r", encoding="utf-8").read().split())
    if not targets:
        p.error("Provide texture paths or --list <file>")

    for tex in targets:
        try:
            analyze_one(tex.replace("\\", "/").lower())
        except Exception as exc:
            print(f"{tex}: ERR {exc}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

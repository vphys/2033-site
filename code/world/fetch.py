#!/usr/bin/env python3
"""Automatic CC0 scan downloader supporting BOTH Poly Haven AND ambientCG APIs.

Downloads 4K (or 2K) CC0 texture scans into:
  - assets/ph/<id>/{diff,nor_gl,rough,disp,ao}.jpg + assets/ph/index.json (physical metres)
  - assets/acg/<id>/*{Color,NormalGL,Roughness,Displacement,AmbientOcclusion}*.jpg

Usage:
    python3 world/fetch.py --all-recipes              # fetch all 20 scans used by world/recipes.py
    python3 world/fetch.py dirty_concrete snow_02     # fetch specific Poly Haven scan IDs
    python3 world/fetch.py acg:Rust004 acg:Snow006    # fetch specific ambientCG scan IDs
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
import sys
import urllib.request
import zipfile

WORLD_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(WORLD_DIR)
ASSETS_ROOT = os.environ.get("METRO_WORLD_ASSETS", os.path.join(ROOT, "assets"))
PH_DIR = os.path.join(ASSETS_ROOT, "ph")
ACG_DIR = os.path.join(ASSETS_ROOT, "acg")

HEADERS = {"User-Agent": "metro-world-textures/1.0 (CC0 asset fetcher)"}


def _get_json(url, timeout=60):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _download_bytes(url, timeout=180):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _download_file(url, dst, timeout=180):
    tmp = dst + ".tmp"
    req = urllib.request.Request(url, headers=HEADERS)
    total = 0
    with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, "wb") as out:
        while True:
            chunk = resp.read(1 << 16)
            if not chunk:
                break
            out.write(chunk)
            total += len(chunk)
    os.replace(tmp, dst)
    return total


def fetch_polyhaven(scan_id, res="4k", ph_meta=None):
    out_dir = os.path.join(PH_DIR, scan_id)
    os.makedirs(out_dir, exist_ok=True)
    files_json = _get_json(f"https://api.polyhaven.com/files/{scan_id}")
    downloaded = 0

    for short_name, candidates in (
        ("diff", ("Diffuse", "diff", "Color")),
        ("nor_gl", ("nor_gl",)),
        ("rough", ("Rough",)),
        ("disp", ("Displacement",)),
        ("ao", ("AO",)),
    ):
        entry = next((files_json[k] for k in candidates if k in files_json), None)
        if entry is None:
            continue
        dst = os.path.join(out_dir, f"{short_name}.jpg")
        if os.path.isfile(dst) and os.path.getsize(dst) > 0:
            continue
        chosen_res = res if res in entry else max(
            (k for k in entry if k.endswith("k") and k[:-1].isdigit()),
            key=lambda k: int(k[:-1]),
        )
        fmt_entry = entry[chosen_res].get("jpg") or next(iter(entry[chosen_res].values()))
        downloaded += _download_file(fmt_entry["url"], dst)

    # Physical tile dimensions in metres (Poly Haven reports millimetres)
    dims = [2.0, 2.0]
    if ph_meta and scan_id in ph_meta and "dimensions" in ph_meta[scan_id]:
        d = ph_meta[scan_id]["dimensions"]
        if len(d) >= 2 and d[0] and d[1]:
            dims = [round(float(d[0]) / 1000.0, 4), round(float(d[1]) / 1000.0, 4)]
    else:
        try:
            info = _get_json(f"https://api.polyhaven.com/info/{scan_id}")
            d = info.get("dimensions")
            if d and len(d) >= 2 and d[0] and d[1]:
                dims = [round(float(d[0]) / 1000.0, 4), round(float(d[1]) / 1000.0, 4)]
        except Exception:
            pass
    return scan_id, dims, downloaded


def fetch_ambientcg(scan_id, res="4K"):
    clean_id = scan_id[4:] if scan_id.startswith("acg:") else scan_id
    out_dir = os.path.join(ACG_DIR, clean_id)
    os.makedirs(out_dir, exist_ok=True)
    needed_tags = ("Color", "NormalGL", "Roughness", "Displacement", "AmbientOcclusion")
    existing = os.listdir(out_dir)
    if any("Color" in f for f in existing) and any("NormalGL" in f for f in existing):
        return f"acg:{clean_id}", [2.0, 2.0], 0

    meta = _get_json(f"https://ambientcg.com/api/v2/full_json?id={clean_id}&include=downloadData")
    assets = meta.get("foundAssets", [])
    if not assets:
        raise RuntimeError(f"ambientCG asset not found: {clean_id}")
    downloads = assets[0].get("downloadFolders", {}).get("default", {}).get("downloadFiletypeCategories", {}).get("zip", {}).get("downloads", [])
    want = f"{res.upper()}-JPG"
    pick = next((d for d in downloads if d.get("attribute") == want), None)
    if pick is None:
        pick = next((d for d in downloads if "JPG" in str(d.get("attribute", "")).upper()), None)
    if pick is None:
        raise RuntimeError(f"No JPG zip found for ambientCG asset {clean_id}")

    blob = _download_bytes(pick["downloadLink"])
    with zipfile.ZipFile(io.BytesIO(blob)) as zf:
        for member in zf.namelist():
            base = os.path.basename(member)
            if not base or not base.lower().endswith((".jpg", ".jpeg", ".png")):
                continue
            if any(tag in base for tag in needed_tags):
                dst = os.path.join(out_dir, base)
                tmp = dst + ".tmp"
                with open(tmp, "wb") as fh:
                    fh.write(zf.read(member))
                os.replace(tmp, dst)
    return f"acg:{clean_id}", [2.0, 2.0], len(blob)


def all_recipe_scans():
    if WORLD_DIR not in sys.path:
        sys.path.insert(0, WORLD_DIR)
    import recipes
    return sorted({layer["scan"] for r in recipes.T.values() for layer in r["layers"]})


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("scans", nargs="*", help="Poly Haven IDs or acg:<ID> names")
    p.add_argument("--all-recipes", action="store_true", help="Download every scan referenced in world/recipes.py")
    p.add_argument("--res", default="4k", choices=("2k", "4k"), help="Scan resolution (default: 4k)")
    p.add_argument("--jobs", type=int, default=2, help="Parallel downloads (default: 2, polite)")
    args = p.parse_args()

    targets = list(args.scans)
    if args.all_recipes:
        targets = sorted(set(targets) | set(all_recipe_scans()))
    if not targets:
        p.error("Provide scan IDs or pass --all-recipes")

    os.makedirs(PH_DIR, exist_ok=True)
    index_path = os.path.join(PH_DIR, "index.json")
    index = json.load(open(index_path, "r", encoding="utf-8")) if os.path.isfile(index_path) else {}

    ph_targets = [s for s in targets if not s.startswith("acg:")]
    acg_targets = [s for s in targets if s.startswith("acg:")]

    ph_meta = None
    if len(ph_targets) > 2:
        try:
            ph_meta = _get_json("https://api.polyhaven.com/assets?t=textures")
        except Exception:
            ph_meta = None

    total_bytes = 0
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        futs = [pool.submit(fetch_polyhaven, s, args.res, ph_meta) for s in ph_targets]
        futs += [pool.submit(fetch_ambientcg, s, args.res.upper()) for s in acg_targets]
        for fut in futs:
            k, dims, nbytes = fut.result()
            if not k.startswith("acg:"):
                index[k] = dims
            total_bytes += nbytes
            print(f"  {k:32s} {dims[0]:.2f}x{dims[1]:.2f} m  ({nbytes / 1e6:.1f} MB)", flush=True)

    tmp_idx = index_path + ".tmp"
    with open(tmp_idx, "w", encoding="utf-8") as fh:
        json.dump(index, fh, indent=2, sort_keys=True)
    os.replace(tmp_idx, index_path)
    print(f"Done: {len(targets)} scans ready ({total_bytes / 1e6:.1f} MB downloaded)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

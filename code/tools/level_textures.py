#!/usr/bin/env python3
"""Scan Metro 2033 Redux levels (read-only) and list world surface textures by level.

Automatically excludes human, monster, character, weapon, HUD, UI, particle,
detail, sky, water, and invisible/collision textures. Computes real-world surface
area (m^2), median tile size in metres (u x v), floor/wall flatness, and shader
for every texture on every level.

Usage:
    python3 tools/level_textures.py --list-levels [--done-file data/done_textures.txt]
    python3 tools/level_textures.py l02_exhibition [--remaining] [--min-area 5] [--json]
    python3 tools/level_textures.py --export-catalog data/levels.json --done-file data/done_textures.txt
"""
import argparse
import collections
import json
import os
import re
import struct
import sys

import numpy as np

_TOOLS_DIR = os.path.dirname(os.path.abspath(__file__))
if _TOOLS_DIR not in sys.path:
    sys.path.insert(0, _TOOLS_DIR)

from vfx import VFX

# Prefixes for humans/monsters/characters (counted separately as excluded characters)
CHARACTER_PREFIXES = (
    "act/",
    "act34/",
    "human/",
    "monsters/",
    "monster/",
    "npc/",
    "characters/",
)

CHARACTER_KEYWORDS = (
    "corpse",
    "skeleton",
    "zombie",
    "nosach",
    "nosalis",
    "watchm",
    "librarian",
    "darkone",
    "demon",
    "arachnid",
    "spider",
    "rat_",
    "/rat",
    "human",
    "monster",
    "mutant",
    "chr_",
    "npc_",
    "head_",
    "face_",
    "eyeball",
    "hair_",
    "hand_",
    "suit_",
    "stalker_",
    "miller",
    "artyom",
    "bourbon",
    "khan",
    "hunter",
    "ulmann",
    "pavel",
    "woman",
    "child_",
    "body_part",
    "pig_",
)

# Non-world surface prefixes (weapons, UI, particles, detail overlays, water, sky)
NONWORLD_PREFIXES = (
    "wpn/",
    "wpn34/",
    "hud/",
    "ui/",
    "font/",
    "pfx/",
    "fx/",
    "light/",
    "det/",
    "sky/",
    "water/",
    "glass/",
    "intro/",
    "cursor/",
    "editor/",
    "test/",
    "env/",
    "lmap",
    "$",
)

BAD_SHADERS = (
    "invisible",
    "collision",
    "dummy",
    "water",
    "sky",
    "glow",
    "glass",
    "distort",
    "mirror",
    "portal",
    "fog",
    "fx",
)

LEVEL_TITLES = {
    "000": "Main Menu",
    "l00_intro": "Prologue",
    "l01_hunter": "Hunter",
    "l02_exhibition": "Exhibition (VDNKh)",
    "l03_chase": "Chase",
    "l04_riga": "Riga",
    "l05_lost_tunnel": "Lost Tunnel",
    "l08_market": "Market",
    "l09_dead_city_1": "Dead City",
    "l11_dry": "Dry Station",
    "l12_ghosts": "Ghosts",
    "l14_cursed": "Cursed",
    "l15_armory": "Armory",
    "l16_frontline": "Frontline",
    "l17_trolley_combat": "Trolley Combat",
    "l18_depot": "Depot",
    "l19_defence": "Defense",
    "l21_nazi_outpost": "Outpost",
    "l22_black": "Black Station",
    "l23_polis": "Polis",
    "l24_alley": "Alley",
    "l26_depository": "Depository (Library)",
    "l27_archives": "Archives",
    "l28_driving": "Driving to Sparta",
    "l30_darkstar": "Dark Star (D6 Approach)",
    "l32_cave": "Biomass Cave",
    "l33_d6": "D6",
    "l36_ostankino": "Ostankino Tower",
}


def classify_texture(tex, shader=""):
    """Return 'world', 'character', or 'nonworld'."""
    t = tex.replace("\\", "/").lower().strip()
    sh = shader.replace("\\", "/").lower().strip()
    if not t or t == "invalid" or t.endswith(("_bump", "_nm", "_det")):
        return "nonworld"
    if any(t.startswith(p) for p in CHARACTER_PREFIXES):
        return "character"
    if any(k in t for k in CHARACTER_KEYWORDS):
        return "character"
    if any(t.startswith(p) for p in NONWORLD_PREFIXES):
        return "nonworld"
    if sh and any(w in sh for w in BAD_SHADERS):
        return "nonworld"
    return "world"


def _chunks(d, o, e):
    r = []
    while o + 8 <= e:
        i, n = struct.unpack_from("<2I", d, o)
        if o + 8 + n > e:
            break
        r.append((i, o + 8, n))
        o += 8 + n
    return r


def _load_aliases(v):
    p = "content/scripts/texture_aliases.bin"
    if p not in v.paths:
        return {}
    d = v.read(p)
    n = struct.unpack_from("<I", d, 18)[0]
    rec = []
    o = 22
    for _ in range(n):
        if d[o + 4 : o + 8] == b"\0\0\0\0" and d[o + 8 : o + 13] == b"\x09\0\0\0\4":
            o += 4
        k = d.index(b"\x09\0\0\0\4", o)
        rec.append(struct.unpack_from("<2I", d, k + 5))
        o = k + 13
    m = re.search(rb"[a-z0-9_]+\\[\x20-\x7e]+\0", d[o:])
    if not m:
        return {}
    i = m.start() + o
    st = [x.decode("latin1") for x in d[i:].split(b"\0")]
    al = {st[a].replace("\\", "/").lower(): st[b].replace("\\", "/").lower() for a, b in rec if a < len(st) and b < len(st)}
    for k, x in list(al.items()):
        al[k] = al.get(x, x)
    return al


def _tex_exists(v, tex, aliases):
    real = aliases.get(tex, tex)
    return f"content/textures/{real}.bin" in v.paths


def load_done(path):
    if not path or not os.path.isfile(path):
        return set()
    out = set()
    for token in open(path, "r", encoding="utf-8").read().split():
        out.add(token.replace("\\", "/").lower().strip())
    return out


def list_map_levels(v):
    levels = []
    for p in sorted(v.paths):
        if p.startswith("content/maps/2033/") and p.endswith("/level"):
            levels.append(p.split("/")[3])
    return levels


def scan_level(v, level_name, aliases, done_set):
    """Extract all world textures and metrics for one level."""
    p = f"content/maps/2033/{level_name}/level"
    d = v.read(p)
    T = {i: (o, n) for i, o, n in _chunks(d, 0, len(d))}
    if 2 not in T or 3 not in T:
        return {
            "level": level_name,
            "title": LEVEL_TITLES.get(level_name, level_name),
            "total_textures": 0,
            "done_count": 0,
            "remaining_count": 0,
            "excluded_character_count": 0,
            "excluded_nonworld_count": 0,
            "textures": [],
        }

    o, n = T[2]
    k = struct.unpack_from("<H", d, o)[0]
    q = d[o + 2 : o + n]
    mats = []
    i = 0
    while i < len(q) and len(mats) < k:
        fields = []
        try:
            for _ in range(3):
                e = q.index(0, i)
                fields.append(q[i:e].decode("latin1"))
                i = e + 1
        except ValueError:
            break
        mats.append(fields)
        i += 4
        if i < len(q) and len(mats) < k and not (48 <= q[i] <= 122):
            break

    geom_path = p + ".geom_pc"
    geom_data = v.read(geom_path) if geom_path in v.paths else b""
    G = {cid: (co, cn) for cid, co, cn in _chunks(geom_data, 0, len(geom_data))}
    has_geom = 9 in G and 10 in G
    if has_geom:
        V = np.frombuffer(geom_data, np.uint8, G[9][1] // 32 * 32, G[9][0]).reshape(-1, 32)
        I = np.frombuffer(geom_data, "<u2", G[10][1] // 2, G[10][0])

    accum = collections.defaultdict(list)
    excluded_chars = set()
    excluded_nonworld = set()

    for _, a, m in _chunks(d, T[3][0], T[3][0] + T[3][1]):
        C = {x: z for x, z, _ in _chunks(d, a, a + m)}
        if 1 not in C:
            continue
        mi = struct.unpack_from("<H", d, C[1] + 2)[0]
        if mi >= len(mats):
            continue
        sh, tx, ma = mats[mi]
        t = tx.replace("\\", "/").lower().strip()
        cls = classify_texture(t, sh)
        if cls == "character":
            excluded_chars.add(t)
            continue
        if cls != "world":
            excluded_nonworld.add(t)
            continue
        if not _tex_exists(v, t, aliases):
            continue

        if has_geom and 0x15 in C:
            _, vo, vn, io, inn = struct.unpack_from("<5I", d, C[0x15])
            x = V[vo : vo + vn]
            ix = I[io : io + inn].reshape(-1, 3).astype(int)
            if len(ix) and ix.max() < len(x):
                P = x[:, :12].copy().view("<f4")
                uv = (x[:, 24:28].copy().view("<i2").astype(float) + np.c_[x[:, 19], x[:, 23]] / 255.0) / 1024.0
                a_, b_, c_ = P[ix[:, 0]], P[ix[:, 1]], P[ix[:, 2]]
                N = np.cross(b_ - a_, c_ - a_)
                w = np.linalg.norm(N, axis=1) / 2.0
                e1 = uv[ix[:, 1]] - uv[ix[:, 0]]
                e2 = uv[ix[:, 2]] - uv[ix[:, 0]]
                det = e1[:, 0] * e2[:, 1] - e1[:, 1] * e2[:, 0]
                ua = np.abs(det) / 2.0
                ok = (w > 1e-4) & (ua > 1e-7)
                if ok.any():
                    q1, q2 = b_ - a_, c_ - a_
                    safe_det = np.where(det == 0, 1.0, det)[:, None]
                    dU = (q1 * e2[:, 1:2] - q2 * e1[:, 1:2]) / safe_det
                    dV = (q2 * e1[:, 0:1] - q1 * e2[:, 0:1]) / safe_det
                    ny = -N[:, 1] / np.maximum(2.0 * w, 1e-9)
                    accum[t].append((
                        sh,
                        ma,
                        w[ok],
                        np.linalg.norm(dU, axis=1)[ok],
                        np.linalg.norm(dV, axis=1)[ok],
                        np.abs(ny[ok]),
                    ))

    # Also check decals file if present for wallmarks/world decals without static geometry chunks
    dec_path = f"content/maps/2033/{level_name}/level.decals"
    if dec_path in v.paths:
        dec_raw = v.read(dec_path)
        for m_str in re.findall(rb"[a-zA-Z0-9_]+\\[a-zA-Z0-9_\\-]{3,80}", dec_raw):
            t = m_str.decode("latin1").replace("\\", "/").lower()
            cls = classify_texture(t, "")
            if cls == "character":
                excluded_chars.add(t)
            elif cls == "world" and t not in accum and _tex_exists(v, t, aliases):
                accum[t].append(("geometry\\wallmark", "decal", np.array([1.0]), np.array([4.0]), np.array([4.0]), np.array([0.0])))

    rows = []
    for t, entries in accum.items():
        w = np.concatenate([x[2] for x in entries])
        u = np.concatenate([x[3] for x in entries])
        vv = np.concatenate([x[4] for x in entries])
        h = np.concatenate([x[5] for x in entries])

        def wmed(arr):
            order = np.argsort(arr)
            cs = np.cumsum(w[order])
            return float(arr[order][np.searchsorted(cs, cs[-1] * 0.5)])

        sh_cnt = collections.Counter()
        ma_cnt = collections.Counter()
        for x in entries:
            sh_cnt[x[0]] += float(x[2].sum())
            ma_cnt[x[1]] += float(x[2].sum())

        area = round(float(w.sum()), 1)
        mu = round(wmed(u), 2)
        mv = round(wmed(vv), 2)
        flat = round(float((w * (h > 0.7)).sum() / max(w.sum(), 1e-9)), 2)
        short_name = t.split("/")[-1]
        is_done = (t in done_set) or (aliases.get(t, t) in done_set)
        rows.append({
            "tex": t,
            "name": short_name,
            "folder": t.split("/")[0] if "/" in t else "",
            "area_m2": area,
            "tile_m": [mu, mv],
            "flat": flat,
            "shader": sh_cnt.most_common(1)[0][0].replace("\\", "/"),
            "material": ma_cnt.most_common(1)[0][0].replace("\\", "/"),
            "done": is_done,
        })

    rows.sort(key=lambda r: (-r["area_m2"], r["tex"]))
    done_count = sum(1 for r in rows if r["done"])
    return {
        "level": level_name,
        "title": LEVEL_TITLES.get(level_name, level_name),
        "total_textures": len(rows),
        "done_count": done_count,
        "remaining_count": len(rows) - done_count,
        "excluded_character_count": len(excluded_chars),
        "excluded_nonworld_count": len(excluded_nonworld),
        "textures": rows,
    }


def export_catalog(v, done_set, out_path):
    aliases = _load_aliases(v)
    levels = []
    unique_world = {}
    total_excluded_chars = set()

    for lv in list_map_levels(v):
        info = scan_level(v, lv, aliases, done_set)
        levels.append(info)
        for t in info["textures"]:
            cur = unique_world.get(t["tex"])
            if cur is None:
                unique_world[t["tex"]] = {
                    "tex": t["tex"],
                    "name": t["name"],
                    "folder": t["folder"],
                    "total_area_m2": t["area_m2"],
                    "tile_m": t["tile_m"],
                    "shader": t["shader"],
                    "done": t["done"],
                    "levels": 1,
                }
            else:
                cur["total_area_m2"] = round(cur["total_area_m2"] + t["area_m2"], 1)
                cur["levels"] += 1

    # Count character/monster textures globally in content/textures/ for clarity
    for p in v.paths:
        if p.startswith("content/textures/") and p.endswith(".bin"):
            tx = p[len("content/textures/") : -4].lower()
            if classify_texture(tx) == "character":
                total_excluded_chars.add(tx)

    done_unique = sum(1 for x in unique_world.values() if x["done"])
    catalog = {
        "summary": {
            "levels": len(levels),
            "unique_world_textures": len(unique_world),
            "done_unique": done_unique,
            "remaining_unique": len(unique_world) - done_unique,
            "excluded_character_textures_global": len(total_excluded_chars),
        },
        "levels": levels,
    }
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    tmp = out_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(catalog, fh, separators=(",", ":"))
    os.replace(tmp, out_path)
    return catalog


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("level", nargs="?", help="Level ID (e.g. l02_exhibition)")
    p.add_argument("--list-levels", action="store_true", help="List all 28 Metro 2033 Redux levels")
    p.add_argument("--remaining", action="store_true", help="Only show textures not yet in done-file")
    p.add_argument("--min-area", type=float, default=0.0, help="Minimum surface area in m^2")
    p.add_argument("--done-file", default=None, help="Path to done_textures.txt (auto-detected if present)")
    p.add_argument("--export-catalog", help="Export full 28-level JSON catalog to path")
    p.add_argument("--json", action="store_true", help="Output JSON")
    p.add_argument("--game-dir", help="Optional explicit Metro 2033 Redux directory")
    args = p.parse_args()

    default_done = os.path.join(os.path.dirname(_TOOLS_DIR), "data", "done_textures.txt")
    done_path = args.done_file or (default_done if os.path.isfile(default_done) else None)
    done_set = load_done(done_path)

    v = VFX(game_dir=args.game_dir)

    if args.export_catalog:
        cat = export_catalog(v, done_set, args.export_catalog)
        s = cat["summary"]
        print(
            f"Exported {s['levels']} levels, {s['unique_world_textures']} unique world textures "
            f"({s['done_unique']} done, {s['remaining_unique']} remaining; "
            f"{s['excluded_character_textures_global']} character/monster textures excluded) -> {args.export_catalog}"
        )
        return 0

    aliases = _load_aliases(v)

    if args.list_levels or not args.level:
        rows = []
        for lv in list_map_levels(v):
            info = scan_level(v, lv, aliases, done_set)
            rows.append({
                "level": info["level"],
                "title": info["title"],
                "total": info["total_textures"],
                "done": info["done_count"],
                "remaining": info["remaining_count"],
                "excl_char": info["excluded_character_count"],
            })
        if args.json:
            print(json.dumps(rows, indent=2))
        else:
            print(f"{'LEVEL':22s} {'TITLE':24s} {'WORLD':>6s} {'DONE':>5s} {'LEFT':>5s} {'EXCL_CHR':>8s}")
            print("-" * 76)
            for r in rows:
                print(
                    f"{r['level']:22s} {r['title']:24s} {r['total']:6d} "
                    f"{r['done']:5d} {r['remaining']:5d} {r['excl_char']:8d}"
                )
        return 0

    levels = list_map_levels(v)
    if args.level not in levels:
        matches = [lv for lv in levels if args.level.lower() in lv.lower()]
        if len(matches) == 1:
            args.level = matches[0]
        else:
            print(f"Unknown level '{args.level}'. Available: {', '.join(levels)}", file=sys.stderr)
            return 1

    info = scan_level(v, args.level, aliases, done_set)
    texs = [
        t for t in info["textures"]
        if t["area_m2"] >= args.min_area and (not args.remaining or not t["done"])
    ]
    info["textures"] = texs

    if args.json:
        print(json.dumps(info, indent=2))
    else:
        print(
            f"# {info['level']} ({info['title']}) — {len(texs)} shown "
            f"({info['done_count']} done / {info['total_textures']} world textures; "
            f"{info['excluded_character_count']} human/monster textures excluded)"
        )
        print(f"{'STATUS':6s} {'AREA m2':>8s} {'TILE m':>11s} {'FLAT':>5s} {'SHADER':24s} TEXTURE")
        for t in texs:
            st = "DONE" if t["done"] else "TODO"
            tm = f"{t['tile_m'][0]:.1f}x{t['tile_m'][1]:.1f}"
            print(f"{st:6s} {t['area_m2']:8.1f} {tm:>11s} {t['flat']:5.2f} {t['shader']:24s} {t['tex']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Cross-platform read-only detector for Metro 2033 Redux installations.

Checks METRO_GAME_DIR first, then parses Steam libraryfolders.vdf and scans
standard Steam, Flatpak, GOG, Epic, and mounted SteamLibrary locations across
Linux, macOS, and Windows. Never writes to the game directory.

Usage:
    python3 tools/find_game.py [--json]
"""
import argparse
import glob
import json
import os
import platform
import re
import sys

GAME_NAMES = (
    "Metro 2033 Redux",
    "Metro2033Redux",
    "Metro 2033 Redux (GOG)",
)


def _is_game_dir(path):
    if not path or not os.path.isdir(path):
        return False
    return os.path.isfile(os.path.join(path, "content.vfx"))


def _steam_libraries_from_vdf(vdf_path):
    libs = []
    if not os.path.isfile(vdf_path):
        return libs
    try:
        text = open(vdf_path, "r", encoding="utf-8", errors="ignore").read()
    except OSError:
        return libs
    for match in re.finditer(r'"path"\s+"([^"]+)"', text):
        raw = match.group(1).replace("\\\\", "\\")
        if os.path.isdir(raw):
            libs.append(raw)
    return libs


def _candidate_dirs():
    seen = set()

    def add(p):
        if not p:
            return
        norm = os.path.abspath(os.path.expanduser(p))
        if norm not in seen:
            seen.add(norm)
            candidates.append(norm)

    candidates = []
    env_dir = os.environ.get("METRO_GAME_DIR", "").strip()
    if env_dir:
        add(env_dir)

    system = platform.system()
    steam_roots = []

    if system == "Linux":
        steam_roots.extend([
            "~/.local/share/Steam",
            "~/.steam/steam",
            "~/.steam/root",
            "~/.var/app/com.valvesoftware.Steam/.local/share/Steam",
            "~/.var/app/com.valvesoftware.Steam/.steam/steam",
            "~/snap/steam/common/.local/share/Steam",
        ])
        for pat in (
            "/mnt/*/SteamLibrary",
            "/mnt/*/*/SteamLibrary",
            "/media/*/*/SteamLibrary",
            "/run/media/*/*/SteamLibrary",
            "/opt/games/SteamLibrary",
        ):
            steam_roots.extend(glob.glob(pat))
        for pat in (
            "~/Games/Metro 2033 Redux",
            "~/Games/gog/metro-2033-redux/game",
            "~/Games/heroic/Metro 2033 Redux",
            "/mnt/*/Games/Metro 2033 Redux",
        ):
            for p in glob.glob(os.path.expanduser(pat)):
                add(p)

    elif system == "Darwin":
        steam_roots.extend([
            "~/Library/Application Support/Steam",
        ])
        for pat in ("/Volumes/*/SteamLibrary", "~/Games/Metro 2033 Redux"):
            for p in glob.glob(os.path.expanduser(pat)):
                if p.endswith("SteamLibrary"):
                    steam_roots.append(p)
                else:
                    add(p)

    elif system == "Windows":
        pf86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
        pf = os.environ.get("ProgramFiles", r"C:\Program Files")
        steam_roots.append(os.path.join(pf86, "Steam"))
        steam_roots.append(os.path.join(pf, "Steam"))
        for drive in ("C", "D", "E", "F", "G", "H"):
            steam_roots.append(f"{drive}:\\SteamLibrary")
            steam_roots.append(f"{drive}:\\Games\\SteamLibrary")
            for name in GAME_NAMES:
                add(f"{drive}:\\Games\\{name}")
                add(f"{drive}:\\GOG Games\\{name}")
                add(f"{drive}:\\Epic Games\\{name}")
        for name in GAME_NAMES:
            add(os.path.join(pf86, "GOG Galaxy", "Games", name))
            add(os.path.join(pf, "Epic Games", name))

    all_libs = []
    lib_seen = set()
    for root in steam_roots:
        r = os.path.abspath(os.path.expanduser(root))
        if r not in lib_seen and os.path.isdir(r):
            lib_seen.add(r)
            all_libs.append(r)
            for vdf in (
                os.path.join(r, "steamapps", "libraryfolders.vdf"),
                os.path.join(r, "config", "libraryfolders.vdf"),
            ):
                for lib in _steam_libraries_from_vdf(vdf):
                    l = os.path.abspath(lib)
                    if l not in lib_seen:
                        lib_seen.add(l)
                        all_libs.append(l)

    for lib in all_libs:
        for name in GAME_NAMES:
            add(os.path.join(lib, "steamapps", "common", name))
            add(os.path.join(lib, "SteamApps", "common", name))

    return candidates


def find_game(hint=None):
    """Locate Metro 2033 Redux install directory (containing content.vfx), read-only."""
    if hint and _is_game_dir(hint):
        return os.path.abspath(os.path.expanduser(hint)).rstrip("/\\") + os.sep
    for path in _candidate_dirs():
        if _is_game_dir(path):
            return path.rstrip("/\\") + os.sep
    raise FileNotFoundError(
        "Could not locate Metro 2033 Redux (content.vfx not found). "
        "Set the METRO_GAME_DIR environment variable to your install folder, e.g.:\n"
        '  export METRO_GAME_DIR="/path/to/SteamLibrary/steamapps/common/Metro 2033 Redux"'
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--json", action="store_true", help="Output JSON metadata")
    p.add_argument("--hint", help="Optional explicit game directory to check first")
    args = p.parse_args()
    try:
        game_dir = find_game(args.hint)
    except FileNotFoundError as exc:
        if args.json:
            print(json.dumps({"found": False, "error": str(exc)}))
        else:
            print(str(exc), file=sys.stderr)
        return 1

    vfx_path = os.path.join(game_dir, "content.vfx")
    st = os.stat(vfx_path)
    if args.json:
        print(json.dumps({
            "found": True,
            "game_dir": game_dir,
            "vfx_path": vfx_path,
            "vfx_size": st.st_size,
        }, indent=2))
    else:
        print(game_dir)
    return 0


if __name__ == "__main__":
    sys.exit(main())

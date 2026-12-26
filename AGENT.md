# Metro 2033 Redux — World Texture Remaster Playbook (For Coding Agents)

If a human pointed you at this site to help generate 4K PBR world textures for Metro 2033 Redux using their own local copy of the game, follow this playbook end to end.

---

## 0. Hard Rules (Read First)

1. **Game install is strictly READ-ONLY.** Never modify, overwrite, or place files inside the user's Metro 2033 Redux directory. `tools/vfx.py` only reads `content.vfx` and `.vfs*`.
2. **Never distribute copyrighted game files.** Original game textures extracted to `world/src/*.npz` belong to 4A Games / Deep Silver. Never commit, zip, or upload `world/src/`. Only share your authored `world/recipes.py` entries and newly synthesized `world/out/<name>/` PBR sets.
3. **Exclude humans, monsters, weapons, UI, and particles.** `tools/level_textures.py` automatically filters out `act/`, `act34/`, `human/`, `monsters/`, `wpn/`, `hud/`, `ui/`, `font/`, `pfx/`, `fx/`, `sky/`, `water/`, `det/`, and character/creature keywords so you only work on world architectural & environment surfaces.
4. **Stay polite in the background (Eco mode by default).** Do NOT crank threads or GPU to 100% unless the user explicitly asks for `--profile fast`. Default `--profile eco` uses `nice 19`, idle disk I/O (`ionice -c 3` on Linux), ≤35% CPU cores (max 4 threads), 45% GPU duty-cycle micro-yielding, and a 72 °C thermal ceiling so the user's PC stays cool and responsive while you work.

---

## 1. Bootstrap the Kit

Download and unpack the portable, GPU-agnostic kit (or fetch individual files listed in `llms.txt`):

```bash
curl -fsSLO https://vphys.github.io/2033-site/metro-world-textures-kit.tar.gz
tar -xzf metro-world-textures-kit.tar.gz
cd metro-world-textures-kit

python3 -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Optional GPU acceleration (GPU-agnostic — pure PyTorch ops, no vendor C compilers):**
- **NVIDIA CUDA:** `pip install torch --index-url https://download.pytorch.org/whl/cu124`
- **AMD ROCm (Linux):** `pip install torch --index-url https://download.pytorch.org/whl/rocm6.2`
- **Apple Silicon (M1–M4):** `pip install torch`
- **No GPU / skip PyTorch:** works out of the box using the optimized Numba + OpenCV CPU backend (~21–27 s per 4K texture on 4 eco threads).

---

## 2. Find the User's Metro 2033 Redux Install (Read-Only)

Run the cross-platform detector:

```bash
python3 tools/find_game.py --json
```

It automatically checks `METRO_GAME_DIR`, Steam `libraryfolders.vdf` across Linux (native, Flatpak, Snap, `/mnt/*`, `/run/media/*`), macOS, and Windows, plus GOG and Epic folders. If the game lives in a custom directory, ask the user for the path and set:

```bash
export METRO_GAME_DIR="/path/to/Metro 2033 Redux"
```

---

## 3. Discover World Textures by Level (Excluding Humans & Monsters)

List all 28 Metro 2033 Redux levels with their total world texture count, already-done count, remaining count, and excluded character/monster count:

```bash
python3 tools/level_textures.py --list-levels
```

Inspect a specific level, sorted by visible real-world surface area ($m^2$), showing only remaining (un-remastered) textures:

```bash
python3 tools/level_textures.py l02_exhibition --remaining
python3 tools/level_textures.py l02_exhibition --remaining --min-area 20 --json
```

Each row gives you:
- `tex`: exact game texture path (e.g. `concrete/concrete_opalubka_uniq`)
- `area_m2`: total visible surface area on that level (prioritize high-area textures first!)
- `tile_m`: `[u_metres, v_metres]` — the real-world width of one texture repeat (use the median as `m` in your recipe!)
- `flat`: fraction of faces that are horizontal floors/ceilings (`0.0` = walls, `1.0` = floors)
- `shader`: `geometry/default` (opaque), `geometry/default_aref` (cutout), `geometry/wallmark` (multiplicative decal), `special/terrain`

---

## 4. Fetch CC0 Photogrammetry Scans

Fetch all 20 CC0 scans used by the existing 126 recipes (18 Poly Haven + 2 ambientCG):

```bash
python3 world/fetch.py --all-recipes
```

You can also fetch any additional Poly Haven ID or ambientCG ID (`acg:<ID>`) as needed for new textures:

```bash
python3 world/fetch.py red_brick_03 asphalt_02 acg:Concrete034
```

All scans are CC0 (public domain) and cached under `assets/ph/` and `assets/acg/`.

---

## 5. Author a New World Texture Recipe (The Core Loop)

Read `GUIDE.md` for full details on every DSL preset and parameter. For each target texture `<folder>/<name>` from `level_textures.py`:

### Step A — Analyze the original texture
```bash
python3 world/keys.py concrete/concrete_opalubka_uniq
```
This extracts the original diffuse + `_bump` + detail map into `world/src/` (read-only from `content.vfx`) and prints:
- Native resolution (`512px`, `1024px`, `2048px`)
- Tiling detection (`tile` vs `Yn`/`nY`/`nn`)
- Cutout alpha share (if any) and average gloss
- Top 3 dominant sRGB key colors via k-means in CIE LAB

### Step B — Add a recipe to `world/recipes.py`
Pick the matching CC0 material preset(s) (`C`, `CW`, `CD`, `CB`, `P`, `PW`, `PT`, `PM`, `R`, `R4`, `ST`, `S`, `SN`, `W`, `WO`, `WR`, `M`, `RB`, `DB`, `MO`) and set `m` from `level_textures.py`'s `tile_m`:

```python
t("concrete_opalubka_uniq", "concrete", 4.5, CW(108, 104, 98), relief=0.04)
```

For multi-material textures (e.g. painted metal with rust, or concrete with snow), list 2–4 layers with their dominant sRGB key colors from `keys.py` (and optional `box=[(x0,y0,x1,y1)]` regions for doors/panels, or `mul=1` for `geometry/wallmark` multiplicative stains).

### Step C — Fast 2K preview & visual check
```bash
python3 world/wt.py concrete_opalubka_uniq --n 2048 --show --profile eco
```
Open `world/out/concrete_opalubka_uniq/preview.jpg`. It renders **original (left) vs remaster (right)** under the exact same GGX raking lamp at three zoom levels: whole tile, **1.2 m** wide, and **0.35 m** wide.

Check honestly:
1. **Color & brightness match:** `colour_off` printed in the log should be `< 3.0 / 255`. No blown-out highlights, no washed-out greys, no shifted hues.
2. **True physical scale:** concrete pores, bricks, wood grain, and rust flakes look right at 1.2 m and 0.35 m (adjust `m` or layer `zoom=` if oversized/undersized).
3. **Material separation:** on multi-layer textures, snow/paint/rust sits cleanly where the original has it with crisp relief-broken borders (tune `soft`, `bias`, `chroma`, or `box`).
4. **Tiling & relief:** no obvious seams across borders on tiling surfaces; relief catches raking light naturally without looking plastic (`relief`, `bump`, `rough`).

Iterate at `--n 2048 --show` (takes only ~3–5 seconds!) until `preview.jpg` is plainly better than the original at every zoom level.

### Step D — Generate final 4K PBR outputs in Eco mode
For a single texture:
```bash
python3 world/wt.py concrete_opalubka_uniq --n 4096 --profile eco
```
Or batch-generate multiple finished recipes in the background (Ctrl+C safe, atomic writes, resumes cleanly):
```bash
python3 world/batch.py --n 4096 --profile eco --resume concrete_opalubka_uniq floor_zemla stucco_potolok_stucaturka
```
Use `python3 world/page.py` to review all generated textures in a local browser at `http://127.0.0.1:8035/`, or `python3 world/look.py review.jpg name1 name2` to create a compact multi-texture comparison strip.

---

## 6. Performance Profiles & Background Controls

| Profile | OS Priority | CPU Threads | GPU Duty | Cooldown | Temp Cap | Use Case |
|---|---|---|---|---|---|---|
| `eco` *(default)* | `nice 19` + idle I/O | ≤35% (max 4) | 45% | 2.0 s | 72 °C | Quiet background run while browsing/working |
| `balanced` | `nice 10` | ≤55% (max 8) | 72% | 0.5 s | 78 °C | Light desktop use |
| `fast` | `nice 5` | ≤80% (max 16) | 95% | 0.0 s | 84 °C | Dedicated / overnight batch |

All flags work on both `world/wt.py` and `world/batch.py`:
- `--device auto|cuda|rocm|mps|cpu`
- `--profile eco|balanced|fast`
- `--threads N` / `--gpu-duty 0.45` / `--cooldown 2.0` / `--max-temp 72`
- `--pause-on-game` (Linux: automatically pauses if `metro` starts)
- `--resume` (skips any texture that already has a valid `out/<name>/info.json`)
- `--shard 0/2` (split work cleanly across multiple contributors or PCs)

---

## 7. Packaging Your Contribution

When handing back finished world textures, include **ONLY**:
1. Your added recipe lines from `world/recipes.py` (and any new CC0 scan IDs used).
2. For each finished texture `world/out/<name>/`:
   - `BaseColor.png` (4096×4096 sRGB, RGBA if `alpha != "none"`)
   - `Normal.png` (4096×4096 OpenGL +Y up)
   - `ORM.png` (4096×4096: R=AO, G=Roughness, B=Metallic)
   - `Height.png` (2048×2048 16-bit grayscale)
   - `info.json`
   - `preview.jpg`

**NEVER include** `world/src/` (extracted original game textures) or any file from the Metro 2033 Redux installation directory.

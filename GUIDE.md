# World Texture Remaster Guide & Recipe Reference

This guide documents how `world/wt.py` transforms low-resolution Metro 2033 Redux world textures (512–1024 px) into physically accurate 4K PBR material sets (`BaseColor`, `Normal`, `ORM`, `Height`) driven by CC0 photogrammetry scans.

---

## How the 5-Step Synthesis Pipeline Works

1. **Reproduce the In-Game Original (`original` + `ingame`):**
   Reads the highest mip of the game's base diffuse, its `_bump` map (`R`=detail mask, `G`=gloss, `A`=height), and its tiled detail map (`det\*` + `tx, ty, ti` from the texture `.bin`). Computes the exact lit diffuse colour the engine actually shows, separates macro brightness from pixel noise, and detects whether the texture tiles seamlessly (`TILE = [up_down, left_right]`).
2. **Material Segmentation (Multi-Layer Recipes):**
   For textures combining multiple materials (e.g. concrete + snow, painted steel + rust, plaster + brick), each layer specifies an sRGB `key=(R, G, B)` colour from the original. Distances are evaluated in CIE LAB space and modulated by each scan's own high-frequency height map (`edge` / `rough_edge`) so transitions break crisply along real flakes, mortar lines, and snow crusts at 4K rather than fuzzy upscaled pixels. Optional normalized `box=[(x0, y0, x1, y1)]` masks restrict layers to specific panel regions (e.g. doors and windows).
3. **Luminance-Guided Image Quilting (`quilt`):**
   Each CC0 scan is resampled to its true physical resolution (`pixels_per_metre * scan_metres * zoom`) and laid across the 4K tile in overlapping patches. Patch offsets are chosen via FFT cross-correlation to follow the original texture's light and dark structure while tracking a usage heatmap to prevent repetition. Overlap seams are cut along the minimum-error path using a Numba dynamic programming solver (`_cut`).
4. **Coarse-to-Fine Colour & Detail Fusion:**
   - **Coarse colour** comes from the original texture inside each material mask (so level lighting, stains, and artistic mood stay 100% faithful).
   - **Fine micro-colour & surface variation** comes from the CC0 scan (`contrast`, `tint`, `sat`).
   - **Real original features** (cracks, panel grooves, mortar pits) survive via soft noise thresholding (`core()`), while low-res compression noise is discarded in favour of the scan.
   - **Roughness** comes from the scan, steered by the original `_bump` gloss channel (`gloss`).
5. **Physical Height, Normals & Multi-Scale AO:**
   Macro relief (`Ho * relief`), recessed pits (`pit`), layer thickness (`thick`, e.g. raised paint coats or snow drift), and scan displacement (`depth`) sum into a physical height field in metres. OpenGL `+Y` up normal slopes are derived from the height field and blended with the scan's own normal slopes (`bump`). Multi-scale screen-space-like cavity occlusion (`4 mm`, `16 mm`, `60 mm`) multiplies the scan's AO into `ORM.R`.

---

## Output File Specification

Every finished texture in `world/out/<name>/` contains:

| File | Resolution & Format | Channels / Convention |
|---|---|---|
| `BaseColor.png` | 4096×4096 8-bit sRGB | RGB (`alpha="none"`) or RGBA (`alpha="cutout"` or `"blend"`) |
| `Normal.png` | 4096×4096 8-bit linear | OpenGL tangent-space (`+X` right, `+Y` up, `+Z` out) |
| `ORM.png` | 4096×4096 8-bit linear | glTF 2.0 packed: **R** = Occlusion, **G** = Roughness, **B** = Metallic |
| `Height.png` | 2048×2048 16-bit grayscale | Normalized height field; physical range in `info.json` (`height_mm`) |
| `info.json` | JSON metadata | `metres`, `pixels`, `height_mm`, `px_per_m`, `alpha` (`none`\|`cutout`\|`blend`) |
| `preview.jpg` | 1520×2280 JPEG | 3 rows (whole tile, 1.2 m, 0.35 m), original left vs remaster right under identical GGX lamp |

---

## Recipe DSL (`world/recipes.py`)

```python
t(name, folder, m, *layers, **options)
```

### Built-In Material Layer Presets

| Preset | CC0 Scan | Intended Material | Key Defaults |
|---|---|---|---|
| `C(r,g,b)` | `concrete_floor_damaged_01` | Worn concrete floors & slabs | `depth=.006, contrast=1.25, bump=1.4` |
| `CW(r,g,b)` | `concrete_wall_006` | Poured concrete walls | `depth=.005, contrast=1.2, bump=1.2` |
| `CD(r,g,b)` | `dirty_concrete` | Grimy tunnel formwork concrete | `depth=.005, contrast=1.1` |
| `CB(r,g,b)` | `coral_fort_wall_01` | Broken concrete / exposed aggregate | `depth=.02, rough=.92, tint=.5` |
| `P(r,g,b)` | `grey_plaster_02` | Raw mineral plaster / mortar | `depth=.003, rough=.86` |
| `PW(r,g,b)` | `plastered_wall_03` | Smoother interior plaster | `depth=.002, rough=.80` |
| `PT(r,g,b)` | `painted_plaster_wall` | Old flaking wall paint | `thick=.0018, rough=.55, depth=.001` |
| `PM(r,g,b)` | `green_metal_rust` | Painted steel / doors / lockers | `thick=.0005, rough=.46, tint=0` |
| `R(r,g,b)` | `rust_coarse_01` | Heavy flaking rust | `depth=.002, rough=.88, contrast=1.25` |
| `R4(r,g,b)` | `acg:Rust004` | Smoother wet/sheet rust | `depth=.0015, rough=.80` |
| `ST(r,g,b)` | `green_metal_rust` | Bare / zinc-coated steel | `rough=.45, metal=.4, tint=0` |
| `S(r,g,b)` | `snow_02` | Thin crusted snow / frost | `thick=.003, round=5, zoom=.6, rough=.8` |
| `SN(r,g,b)` | `snow_02` | Deep soft snowdrifts | `thick=.02, round=16, depth=.02, rough=.75` |
| `W(r,g,b)` | `wood_table_worn` | Varnished / aged wood | `depth=.0008, rough=.50` |
| `WO(r,g,b)` | `oak_veneer_01` | Furniture wood veneer | `depth=.0004, rough=.45` |
| `WR(r,g,b)` | `rough_wood` | Raw rough-sawn planks | `depth=.004, rough=.85` |
| `M(r,g,b)` | `brushed_concrete_2` | Dull marble / cut stone facing | `depth=.001, rough=.45` |
| `RB(r,g,b)` | `rubble` | Coarse rubble & debris | `depth=.03, rough=.92` |
| `MO(r,g,b)` | `concrete_moss` | Mossy damp concrete | `depth=.004, rough=.95` |

### Key Texture-Level & Layer-Level Options

- **`m`**: real-world width of one full repeat in metres (read directly from `tools/level_textures.py`). Crucial: wrong `m` makes concrete grain or wood pores look miniature or giant.
- **`relief`** *(default `0.02`)*: macro height relief in metres derived from the original's `_bump` height channel (`0.005` for thin stains, `0.03–0.06` for concrete slabs/floors, `0.15–0.4` for terrain).
- **`soft`** *(default `1.2`)*: softness of LAB colour segmentation between layers (`1.2` crisp paint chips, `4.0–7.0` soft snow/concrete transitions).
- **`rag`** *(default `0.38`)* / **`sharp`** *(default `0.5`)*: organic edge breakup and overshoot-free unsharp masking. Use `rag=0.15–0.25, sharp=1.0` for crisp architectural panels, doors, gratings, and machinery.
- **`rot=1`** (per layer): rotates the scan 90° (e.g. horizontal wood planks instead of vertical).
- **`box=[(x0, y0, x1, y1), ...]`** (per layer): restricts a layer to normalized UV rectangles (0..1), optionally feathered with `boxsoft=0.02`.
- **`mul=1`**: for `geometry/wallmark` multiplicative stains (where stock RGB 128 = transparent). Converts them to alpha-blended PBR sets (`alpha="blend"`).
- **`soft_alpha=1`**: preserves smooth alpha falloff on snow/blood/debris decals instead of sharpening alpha into a hard cutout.
- **`at=(u, v)`**: chooses the focal point (0..1) for the 1.2 m and 0.35 m preview crops in `preview.jpg`.

---

## Optimization & Eco Background Architecture

The original CPU script held all 4K layers in float32 simultaneously (~8.3 GB peak RAM) and used `np.ix_` fancy-indexing copies on every quilt patch (~45–97 s per 4K texture at 100% CPU). This portable version (`world/backend.py` + `world/wt.py`) delivers identical visual quality with:

1. **Zero-copy packed 8-channel float16 quilting:** Packs `[R, G, B, Nx, Ny, Rough, Height, AO]` into `(8, S, S)` and blends wrapped patches using contiguous slice spans — zero `np.ix_` copies.
2. **Precomputed constant FFT energy:** Eliminates redundant `rfft2`/`irfft2` calls on the constant patch window across every patch iteration.
3. **Zero-im2col GPU Gaussian pyramid blur:** On GPU (CUDA, ROCm, or Apple MPS), uses symmetric shifted-sum 1D separable passes over a power-of-2 pyramid — eliminating multi-GB MIOpen/cuDNN workspace allocations and cutting peak VRAM from 7.25 GB down to ~3.0 GB.
4. **GPU-agnostic pure PyTorch + Numba CPU parity:** Runs identically on NVIDIA CUDA, AMD ROCm, Apple Silicon MPS, and CPU-only systems (zero vendor-specific CUDA/HIP C code).
5. **Eco background pacing (default):** Low OS priority (`nice 19` / `BELOW_NORMAL`), Linux idle disk I/O (`ionice -c 3`), capped CPU thread pools (≤35% cores), vendor-agnostic 45% GPU duty-cycle micro-yielding, thermal ceiling (72 °C default), and atomic `.tmp` → rename checkpointing with `--resume`.

### Verified 4K Benchmarks (4096×4096, `eco` Profile)

| Texture | Layers | GPU `eco` (45% duty, 4 CPU threads) | CPU-only `eco` (4 threads, `nice 19`) | Colour Drift vs Original |
|---|---|---|---|---|
| `concrete_beton_floor` | 1 | **16.2 s** (1.5 s synth, 3.03 GB VRAM, 58 °C peak) | **21.5 s** (3.60 GB RAM) | **1.78–1.93 / 255** |
| `concrete_beton_snow` | 2 | **16.8 s** (3.3 s synth, 3.23 GB VRAM, 58 °C peak) | **26.9 s** (3.97 GB RAM) | **1.04–1.09 / 255** |

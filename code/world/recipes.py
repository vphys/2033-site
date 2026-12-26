"""Recipes for world/wt.py: which CC0 material scan goes where on each Metro 2033 Redux texture.

Fields:
  - m      : real-world metres one tile repeat covers in levels (from tools/level_textures.py)
  - layers : list of material layers, each with a CC0 scan + sRGB key color that marks it
             in the original texture (plus optional thick, rough, metal, depth, box, zoom, rot)
  - relief : macro height relief from the original's height map (metres)
  - mul    : 1 for multiplicative wallmarks/decals (converted to alpha-blended PBR)
  - soft_alpha : 1 to preserve soft alpha gradients instead of sharpening to cutout
"""
import os

T = {}


def t(name, folder, m, *layers, **k):
    tex = f"{folder}/{name}" if folder else name
    T[name] = dict(tex=tex, m=m, layers=list(layers), **k)


L = lambda scan, key, d, k: dict(dict(scan=scan, key=key, **d), **k)

# Reusable material layer presets (Poly Haven & ambientCG CC0 scans)
C = lambda *c, **k: L("concrete_floor_damaged_01", c, dict(depth=0.006, contrast=1.25, bump=1.4), k)       # worn concrete
CW = lambda *c, **k: L("concrete_wall_006", c, dict(depth=0.005, contrast=1.2, bump=1.2), k)               # poured wall
CD = lambda *c, **k: L("dirty_concrete", c, dict(depth=0.005, contrast=1.1), k)
CB = lambda *c, **k: L("coral_fort_wall_01", c, dict(depth=0.02, contrast=1.1, rough=0.92, tint=0.5), k)   # broken aggregate
P = lambda *c, **k: L("grey_plaster_02", c, dict(depth=0.003, rough=0.86, contrast=1.2), k)                # raw plaster
PW = lambda *c, **k: L("plastered_wall_03", c, dict(depth=0.002, rough=0.8, contrast=1.2), k)
PT = lambda *c, **k: L("painted_plaster_wall", c, dict(thick=0.0018, round=1.5, rough=0.55, depth=0.001), k)  # old wall paint
PM = lambda *c, **k: L("green_metal_rust", c, dict(thick=0.0005, round=1.3, rough=0.46, rvar=1.0, depth=0.0006, tint=0.0, contrast=1.1), k)  # painted steel
R = lambda *c, **k: L("rust_coarse_01", c, dict(depth=0.002, rough=0.88, contrast=1.25), k)                # rust
R4 = lambda *c, **k: L("acg:Rust004", c, dict(depth=0.0015, rough=0.8, contrast=1.1, tint=0.6), k)
ST = lambda *c, **k: L("green_metal_rust", c, dict(rough=0.45, rvar=1.3, depth=0.0004, tint=0.0, metal=0.4, gain=1.12), k)  # bare/zinc steel
S = lambda *c, **k: L("snow_02", c, dict(thick=0.003, round=5, depth=0.005, rough=0.8, tint=0.3, sat=0.95, bias=3, contrast=1.2, zoom=0.6), k)  # crusted snow
SN = lambda *c, **k: L("snow_02", c, dict(thick=0.02, round=16, depth=0.02, rough=0.75, tint=0.3), k)      # deep soft snow
W = lambda *c, **k: L("wood_table_worn", c, dict(depth=0.0008, rough=0.5, contrast=1.2), k)                # varnished wood
WO = lambda *c, **k: L("oak_veneer_01", c, dict(depth=0.0004, rough=0.45, contrast=1.2), k)
WR = lambda *c, **k: L("rough_wood", c, dict(depth=0.004, rough=0.85), k)
M = lambda *c, **k: L("brushed_concrete_2", c, dict(depth=0.001, rough=0.45, contrast=1.1), k)             # dull stone facing
RB = lambda *c, **k: L("rubble", c, dict(depth=0.03, rough=0.92, tint=0.7), k)
DB = lambda *c, **k: L("concrete_debris", c, dict(depth=0.02, rough=0.92, tint=0.7), k)
MO = lambda *c, **k: L("concrete_moss", c, dict(depth=0.004, rough=0.95, tint=0.4), k)

c, me, st, sn, pr = "concrete", "metal", "stucco", "snow", "props"

# ---- brick and concrete
t("bricks_kirpic_1", "bricks", 4.0, P(145, 143, 139), C(85, 81, 76), relief=0.03)
t("concrete_beton_floor", c, 7.0, C(75, 68, 60), relief=0.05, at=(0.6, 0.12))
t("concrete_beton_snow", c, 7.0, C(75, 68, 60), S(190, 198, 210), relief=0.04, soft=5.0, at=(0.35, 0.45))
t("concrete_big_d6", c, 8.0, CW(125, 120, 114), R(88, 66, 58), relief=0.05, at=(0.47, 0.45))
t("concrete_fontan_01", c, 8.0, CW(76, 72, 67), relief=0.03)
t("concrete_opalubka_tunnel", c, 4.5, CD(107, 104, 96), relief=0.03)
t("concrete_ostankino", c, 30.0, CW(76, 72, 65), relief=0.15, at=(0.3, 0.6))
t("concrete_razlom_test", c, 3.6, C(116, 116, 115, contrast=1.4, bump=1.6), relief=0.05, rag=0.5)
t("concrete_snow_break_floor", c, 2.8, CB(70, 68, 62), SN(197, 201, 202), relief=0.004, soft=3.0, at=(0.5, 0.22))
t("concrete_tile_07", c, 14.0, CW(91, 86, 77), relief=0.06)
t("concrete34_concrete_walls_01", "concrete34", 5.2, C(141, 137, 130), relief=0.03, at=(0.5, 0.55))

# ---- doors
t("door_04", "door", 3.4, PM(112, 112, 112), PM(165, 98, 48), PT(205, 200, 188, thick=0.0006), R(88, 58, 42), relief=0.02, rag=0.25, sharp=1.0, at=(0.33, 0.5))
t("door_1", "door", 2.4, PM(125, 145, 118), R(75, 58, 50), relief=0.012, rag=0.25, sharp=1.0, at=(0.5, 0.2))
t("door_9", "door", 3.4, PT(150, 125, 116, box=[(0, 0, 0.51, 1)], rough=0.5), W(108, 84, 60, box=[(0.51, 0, 1, 1)]), relief=0.015, rag=0.2, sharp=1.0, at=(0.45, 0.25))
t("door_dver_b", "door", 3.5, W(125, 80, 38), PT(112, 116, 100, thick=0.0004), relief=0.014, rag=0.2, sharp=1.0, at=(0.3, 0.35))
t("door_met_resotkam", "door", 5.0, PM(110, 126, 114), PM(138, 132, 128), R(78, 54, 42), relief=0.02, rag=0.25, sharp=1.0, at=(0.45, 0.35))

# ---- floors
t("floor_asphalt_snow", "floor", 9.0, C(106, 106, 106), S(180, 183, 183), relief=0.02, soft=4.0)
t("floor_beton_pol_dirt", "floor", 5.0, C(91, 87, 82), relief=0.06)
t("floor_beton_pol_dirt3", "floor", 4.0, C(87, 81, 73), relief=0.06, at=(0.7, 0.45))
t("floor_fence_metall_01", "floor", 1.2, R(92, 70, 54), ST(140, 133, 124), relief=0.008, rag=0.2, sharp=1.0, at=(0.4, 0.4))
t("floor_fence_metall_02", "floor", 4.0, PM(150, 144, 133), R(85, 74, 62), relief=0.03, rag=0.2, sharp=1.0, at=(0.45, 0.5))
t("floor_pol_musor_kroska", "floor", 3.75, C(121, 113, 103), relief=0.07, at=(0.35, 0.3))
t("floor_reshetka", "floor", 0.9, R(58, 53, 47), relief=0.01, rag=0.15, sharp=1.0, at=(0.5, 0.3))

# ---- metal
t("metal_07", me, 3.8, PM(160, 150, 140), R(112, 82, 68), relief=0.01, at=(0.4, 0.7))
t("metal_08_mokriy", me, 2.5, R4(63, 39, 39, rough=0.42), relief=0.05)
t("metal_armatura", me, 0.6, R(74, 66, 57), relief=0.006, rag=0.2)
t("metal_armatura_snow", me, 0.3, R(70, 56, 48), S(176, 169, 163, thick=0.002), relief=0.004, rag=0.2, soft=4.0, at=(0.5, 0.12))
t("metal_bolt", me, 1.0, R(67, 46, 37), relief=0.005, pit=0.002, rag=0.2, sharp=1.0, at=(0.8, 0.8))
t("metal_budk", me, 5.0, PM(118, 112, 100), R(80, 68, 60), relief=0.02, rag=0.2, sharp=1.0, at=(0.5, 0.45))
t("metal_corr_dsc", me, 3.0, R(80, 69, 65, contrast=1.1), R4(125, 82, 52), relief=0.012, at=(0.55, 0.55))
t("metal_corr_snow", me, 1.8, PM(107, 103, 106), S(185, 186, 190, thick=0.0015, bump=0.6), relief=0.005, pit=0.002, soft=5.0, at=(0.5, 0.7))
t("metal_d5", me, 2.2, PM(88, 80, 62), R(58, 49, 42), relief=0.008)
t("metal_d8", me, 1.5, R(115, 91, 79), relief=0.008)
t("metal_djural", me, 2.3, ST(150, 155, 148), relief=0.008, pit=0.002, rag=0.12, sharp=1.0, at=(0.5, 0.45))
t("metal_flanec_01", me, 0.4, ST(145, 138, 128), R(78, 55, 42), relief=0.003, pit=0.0015, rag=0.2, sharp=1.0, at=(0.3, 0.3))
t("metal_germo", me, 7.4, PM(92, 56, 50), PM(100, 100, 104), PM(150, 118, 55), R(50, 40, 37), relief=0.04, rag=0.2, sharp=1.0, at=(0.25, 0.6))
t("metal_grating_kal", me, 1.5, R(92, 78, 65, depth=0.003), R(20, 16, 13), relief=0.03, rag=0.2, sharp=1.0, at=(0.35, 0.4))
t("metal_kr", me, 2.4, PT(148, 115, 62, thick=0.0022), P(165, 168, 155), relief=0.016, at=(0.45, 0.55))
t("metal_kr_mas", me, 3.0, R(82, 68, 60, contrast=1.05), relief=0.02, rag=0.25, at=(0.6, 0.6))
t("metal_l21", me, 1.3, PM(122, 120, 118), R(80, 69, 57), S(178, 182, 188, thick=0.003), relief=0.01, rag=0.25, soft=3.0, at=(0.2, 0.2))
t("metal_l21_02", me, 7.0, PM(122, 120, 115), R(80, 69, 57), S(178, 180, 184, thick=0.005), relief=0.04, rag=0.15, soft=3.0, at=(0.3, 0.5))
t("metal_l21_03", me, 6.5, PM(112, 112, 112), R(66, 59, 52), S(178, 182, 188, thick=0.005), relief=0.04, rag=0.2, soft=3.0, at=(0.4, 0.4))
t("metal_l21_list", me, 1.1, PM(140, 148, 157), S(172, 180, 190, thick=0.0015), relief=0.006, rag=0.25, soft=5.0, at=(0.5, 0.3))
t("metal_l21_list_02", me, 1.0, PM(140, 148, 157), S(172, 180, 190, thick=0.0015), relief=0.006, rag=0.25, soft=5.0, at=(0.3, 0.5))
t("metal_l21_ser", me, 1.9, PM(135, 140, 145), R(90, 58, 42), relief=0.004, at=(0.5, 0.3))
t("metal_lest", me, 3.0, R4(80, 56, 52), relief=0.03)
t("metal_list_sifer", me, 6.0, R(112, 92, 74), PM(150, 135, 118), relief=0.05, rag=0.25, at=(0.5, 0.6))
t("metal_plankbronz", me, 5.0, PM(132, 112, 98, box=[(0, 0.535, 1, 1), (0.38, 0, 1, 1)]), SN(190, 190, 186, box=[(0, 0, 0.44, 0.535)], thick=0.006, bias=6), boxsoft=0.02, relief=0.02, rag=0.2, sharp=1.0, at=(0.4, 0.45))
t("metal_roof", me, 8.0, ST(95, 95, 96, rough=0.55), R(75, 62, 56), relief=0.04, rag=0.2, sharp=1.0)
t("metal_rust_balka_snow", me, 2.4, R(85, 60, 48), PM(118, 108, 108), S(188, 190, 193), relief=0.04, soft=2.5, rag=0.25, at=(0.5, 0.35))
t("metal_rustmixed", me, 2.3, R(130, 95, 58), PT(172, 166, 158, thick=0.0008), relief=0.01)
t("metal_shaft", me, 3.0, PM(95, 93, 81), R(70, 58, 46), relief=0.012, rag=0.25, at=(0.5, 0.45))
t("metal_shifer", me, 0.87, ST(120, 128, 130), relief=0.006, pit=0.0, rag=0.1, noise=2.5)
t("metal_tile", me, 1.2, dict(scan="metal_plate", key=(84, 78, 72), keep=0.0, own=9.0, depth=0.004, rough=0.55, contrast=1.0, tint=0.6, metal=0.5, follow=0.3, zoom=1.9), dict(scan="metal_plate", key=(120, 78, 48), keep=0.0, own=5.0, depth=0.004, rough=0.85, contrast=1.1, tint=0.6, follow=0.3, zoom=1.9, wide=1.3), relief=0.0, dark=0.0, rag=0, noise=3.0, same=1, soft=4.0)
t("metal_truba8", me, 2.5, PM(102, 106, 106), R(84, 64, 52), relief=0.01, at=(0.5, 0.5))
t("metal_tube_snow", me, 3.0, R(88, 77, 68), dict(scan="acg:Snow006", key=(180, 190, 204), rough=0.32, thick=0.012, round=10, depth=0.004, tint=0.2, contrast=0.9, bias=3), relief=0.03, soft=5.0, at=(0.5, 0.35))
t("metal34_red_01", "metal34", 2.4, PM(125, 62, 54), PM(112, 104, 102), R(58, 44, 40), relief=0.03, at=(0.4, 0.4))

# ---- props and machine sheets
A_ = dict(rag=0.2, sharp=1.0)
t("props_bibl_lepnina", pr, 8.0, PW(112, 105, 94, depth=0.003), relief=0.12, at=(0.3, 0.25), **A_)
t("props_boiler-room01", pr, 2.2, PM(82, 80, 78), PM(115, 58, 54), R(78, 54, 40), relief=0.02, at=(0.3, 0.6), **A_)
t("props_boiler-room01_2", pr, 2.2, PM(84, 80, 76), PT(125, 118, 114, thick=0.0006), R(55, 48, 44), relief=0.02, at=(0.7, 0.6), **A_)
t("props_cond", pr, 2.5, PM(172, 163, 146), R(102, 74, 63), relief=0.015, at=(0.4, 0.4))
t("props_germozatvor_door", pr, 7.0, PM(84, 40, 38), PM(72, 78, 84), R(42, 31, 28), relief=0.06, at=(0.45, 0.45), **A_)
t("props_kran", pr, 1.7, PM(170, 135, 62), R(88, 64, 46), PM(98, 94, 104), PT(205, 200, 186, rough=0.25, bump=0.4), relief=0.008, pit=0.002, at=(0.75, 0.45), **A_)
t("props_lamp_arc_discharge", pr, 1.3, PM(178, 171, 160), PM(136, 128, 110), R(92, 48, 42), PM(190, 186, 184, box=[(0.41, 0, 0.57, 1)], rough=0.22, bump=0.15, bias=40), relief=0.006, pit=0.002, at=(0.35, 0.5), **A_)
t("props_lamp_nastennaya", pr, 0.33, PM(62, 66, 58, rough=0.12, bump=0.3), PM(210, 209, 203, rough=0.4, bump=0.5), noise=2.5, relief=0.0025, pit=0.0006, at=(0.7, 0.25), **A_)
t("props_lift", pr, 3.5, PM(140, 143, 135), W(62, 30, 34, box=[(0.47, 0, 0.82, 0.6), (0.47, 0.83, 1, 1)]), R(40, 36, 34), relief=0.012, at=(0.55, 0.65), **A_)
t("props_met_skaff", pr, 3.5, PM(168, 162, 149), R(104, 76, 65), relief=0.015, at=(0.4, 0.45), rag=0.25)
t("props_multiprovod_01", pr, 1.2, dict(scan="rough_linen", key=(70, 66, 58), box=[(0, 0, 1, 0.335)], depth=0.001, rough=0.9, tint=0.0), PM(50, 48, 48, rough=0.6, box=[(0, 0.3, 1, 0.66)]), PM(85, 90, 98, rough=0.5, box=[(0, 0.62, 1, 1)]), relief=0.012, at=(0.5, 0.45), **A_)
t("props_setka_rza", pr, 0.45, R(80, 58, 52, depth=0.0008), relief=0.006, rag=0.12, sharp=1.0, at=(0.5, 0.4))
t("props_skaff_cist", pr, 3.0, W(125, 92, 48), PW(108, 95, 80), relief=0.015, at=(0.3, 0.3), **A_)
t("props_wood_skaff", pr, 2.6, WO(107, 75, 39), relief=0.01, at=(0.65, 0.4), rag=0.2)

# ---- snow
t("snow_l10", sn, 12.0, S(188, 193, 195), relief=0.02, mul=1, at=(0.6, 0.25))
t("snow_l17", sn, 4.7, SN(210, 206, 204, contrast=1.2), C(135, 122, 112), relief=0.05, soft=5.0)
t("snow_snowdrift", sn, 6.0, SN(200, 196, 199, contrast=1.2), relief=0.1, at=(0.3, 0.3), rag=0.5)
t("snow_super3_det", sn, 14.0, RB(110, 104, 98), relief=0.12, mul=1, at=(0.55, 0.45))
t("snow_tile_01", sn, 4.75, C(118, 112, 105), S(210, 205, 200), relief=0.04, soft=6.0)
t("snow34_grnd_2", "snow34", 5.0, SN(190, 189, 192, contrast=1.2), R(95, 82, 72), relief=0.08, soft=4.0)

# ---- stone, tiles
t("stone_library_l_marble_snow", "stone", 3.8, M(139, 141, 137, rough=0.6), relief=0.02, at=(0.35, 0.45))
t("stone_marble_l21", "stone", 6.75, M(88, 92, 92), S(168, 177, 181, thick=0.002), relief=0.02, soft=7.0)
t("stone_marble_l21_02", "stone", 3.3, M(76, 79, 78), S(145, 151, 153, thick=0.002), relief=0.012, soft=7.0)
t("stone_stena_marbl_m_03", "stone", 3.5, M(104, 105, 100), S(162, 167, 164, thick=0.002), relief=0.012, soft=7.0)
t("tile_marmur", "tile", 2.0, M(145, 135, 117, rough=0.4), relief=0.012, at=(0.35, 0.4), sharp=1.0, rag=0.2)
t("tile_marmur_koc", "tile", 2.2, C(110, 104, 96), relief=0.06, at=(0.4, 0.35))
t("tile_pol_2", "tile", 4.4, C(112, 110, 104), S(155, 158, 157, thick=0.002), MO(75, 84, 62), relief=0.02, soft=6.0)
t("tile_stena_02", "tile", 3.9, C(115, 114, 112), relief=0.05)
t("tile_stena_l21", "tile", 4.6, C(108, 108, 106), S(184, 190, 193, thick=0.003), relief=0.02, soft=7.0)

# ---- stucco, walls
t("stucco_kr", st, 3.5, PW(82, 77, 68), relief=0.05, at=(0.5, 0.55), rag=0.2)
t("stucco_potolok", st, 7.0, PW(124, 119, 109), relief=0.03, at=(0.45, 0.5))
t("stucco_potolok1", st, 7.0, P(133, 131, 121, contrast=1.0), relief=0.03)
t("stucco_potolok_2", st, 8.0, PT(156, 159, 162), P(108, 100, 93), relief=0.03)
t("stucco_potolok_old", st, 5.5, P(100, 95, 89), PT(142, 139, 137), relief=0.02, at=(0.4, 0.25))
t("stucco_sten", st, 3.0, P(136, 133, 126), PM(118, 132, 138), relief=0.012, rag=0.12, sharp=1.0, at=(0.35, 0.35))
t("stucco_stucaturka1", st, 6.8, P(140, 139, 136, contrast=1.0), relief=0.02)
t("wall_kraskirpich_s", "wall", 6.6, P(150, 146, 139), PT(196, 189, 172), C(86, 81, 73), relief=0.03, at=(0.5, 0.45))
t("wall_stucaturka_raz", "wall", 4.5, C(132, 128, 118), relief=0.07)
t("wall_stucaturka_stena", "wall", 4.3, PW(172, 170, 166), PT(110, 124, 114), P(120, 100, 88, box=[(0, 0.6, 1, 1)]), relief=0.02, at=(0.4, 0.65))
t("wall_truba_beton", "wall", 4.5, C(90, 84, 75), relief=0.05, at=(0.5, 0.4))

# ---- see-through
t("window_l21", "window", 11.0, SN(150, 152, 160, box=[(0, 0.0, 1, 0.17), (0, 0.26, 1, 0.43), (0, 0.52, 1, 0.70), (0, 0.79, 1, 0.965)], contrast=1.1), PM(48, 72, 84, rough=0.12), R(84, 74, 68), relief=0.08, rag=0.2, sharp=1.0, at=(0.45, 0.45))
t("window_library_l_windows", "window", 7.0, PT(105, 104, 94, box=[(0, 0, 1, 0.42)]), WR(62, 60, 54, box=[(0, 0.4, 1, 1)], depth=0.003), relief=0.05, rag=0.2, at=(0.45, 0.65))
t("wm_kabel_tonnel", "wm", 5.3, PM(70, 64, 63, rough=0.55), R(120, 96, 88), relief=0.02, rag=0.12, sharp=1.0, at=(0.4, 0.65))

# ---- decals / wallmarks
t("wm_grjazpjatno", "wm", 12.0, C(60, 56, 52), relief=0.02, mul=1, at=(0.5, 0.5))
t("wm_ostankinosnow", "wm", 0.9, S(193, 199, 201, bias=0), relief=0.01, soft_alpha=1, at=(0.3, 0.5))
t("wm_potek_01", "wm", 8.0, PW(95, 73, 54), relief=0.005, mul=1, at=(0.55, 0.25))
t("wm_potek_04", "wm", 6.0, P(60, 56, 53), relief=0.01, mul=1)
t("wm_potek_a", "wm", 7.0, PW(93, 83, 72), relief=0.005, mul=1, at=(0.45, 0.3))
t("wm_pyatno_2", "wm", 8.0, PW(118, 106, 92), relief=0.005, mul=1, at=(0.4, 0.4))
t("wm_seben", "wm", 4.2, C(142, 137, 129), relief=0.03, soft_alpha=1)
t("wm_trescina_liana", "wm", 6.5, P(100, 90, 75), relief=0.02, mul=1, at=(0.45, 0.5), dark=1.0)
t("wm_m_pogoreliy", "wm", 6.7, C(50, 45, 42), relief=0.01, mul=1, at=(0.4, 0.5))
t("wm_pyatno", "wm", 7.3, P(150, 146, 142), relief=0.01, mul=1, at=(0.45, 0.5))
t("wm_blood_wm", "part", 2.0, dict(scan="painted_plaster_wall", key=(47, 1, 1), depth=0.0004, rough=0.14, rvar=0.5, tint=0.0, contrast=0.6, bump=0.35), relief=0.003, soft_alpha=1)

# ---- wood
t("wood_doski_snow", "wood", 4.0, WR(68, 63, 55, rot=1), S(222, 221, 221, thick=0.015, round=9), relief=0.03, soft=2.0, at=(0.3, 0.4))
t("wood_skaf_tiles_old", "wood", 2.9, W(88, 66, 48), relief=0.025, at=(0.35, 0.25), **A_)
t("wood_tiles", "wood", 4.0, WO(115, 92, 70), relief=0.006)
t("wood_tiles_old", "wood", 2.9, W(75, 61, 50, rot=1), relief=0.01, at=(0.5, 0.45), rag=0.2)

# ---- terrain
t("terrain_biblio_kotlovan", "terrain", 40.0, SN(235, 232, 229, contrast=1.2), C(100, 92, 84), relief=0.4, soft=5.0)
t("terrain_l21", "terrain", 40.0, C(80, 84, 86), S(150, 162, 168), relief=0.3, soft=5.0)
t("terrain_l21_kusok", "terrain", 40.0, C(125, 121, 116), SN(225, 225, 225), relief=0.3, soft=5.0, at=(0.45, 0.4))

# ---- decals & floor debris
t("decal_concrete2_dmg", "decal", 3.0, CB(118, 110, 97, depth=0.008, bump=0.55, contrast=0.8), relief=0.07, at=(0.25, 0.3))
t("decal_cracks_01", "decal", 3.5, C(110, 107, 103), relief=0.05, at=(0.5, 0.35))
t("decal_leaking_01", "decal", 6.0, PW(95, 88, 82), relief=0.005, mul=1, at=(0.5, 0.15))
t("decal_leaking_02", "decal", 6.0, PW(86, 78, 64), relief=0.01, mul=1, at=(0.4, 0.85))
t("decal_leaking_03", "decal", 6.0, MO(103, 96, 78, tint=0.2), relief=0.03, mul=1, at=(0.65, 0.2))
t("decal_snow3", "decal", 5.0, SN(230, 233, 239), C(110, 98, 85), relief=0.08, soft=2.5)
t("decal_wall", "decal", 4.0, P(150, 149, 145), relief=0.05, at=(0.3, 0.2))
t("garbage34_floor2", "garbage34", 4.0, C(110, 105, 98), relief=0.07, at=(0.3, 0.3))

# Sync canonical paths from world/list.txt when present (new custom recipes keep their explicit folder/name)
_LIST_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "list.txt")
if os.path.isfile(_LIST_PATH):
    _L = {x.split("/", 1)[1]: x for x in open(_LIST_PATH, "r", encoding="utf-8").read().split() if "/" in x}
    for _k in T:
        if _k in _L:
            T[_k]["tex"] = _L[_k]

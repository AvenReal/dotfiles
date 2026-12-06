#!/usr/bin/env python3
"""
Generate a 24-hour dynamic wallpaper cycle (144 frames, every 10 minutes)
based on wallpaper.png, placed in wallpapers/tokyo-nord/.
"""

from collections import deque
from concurrent.futures import ProcessPoolExecutor
import math
from pathlib import Path
import time
import numpy as np
from PIL import Image


# Full 16-color Nord palette + 2 deep Polar Night shadow shades for midnight depth
NORD_PALETTE = np.array([
    [27, 32, 41],     # polar-night shadow #1b2029
    [36, 41, 51],     # polar-night deep   #242933
    [46, 52, 64],     # nord0  #2e3440
    [59, 66, 82],     # nord1  #3b4252
    [67, 76, 94],     # nord2  #434c5e
    [76, 86, 106],    # nord3  #4c566a
    [216, 222, 233],  # nord4  #d8dee9
    [229, 233, 240],  # nord5  #e5e9f0
    [236, 239, 244],  # nord6  #eceff4
    [143, 188, 187],  # nord7  #8fbcbb
    [136, 192, 208],  # nord8  #88c0d0
    [129, 161, 193],  # nord9  #81a1c1
    [94, 129, 172],   # nord10 #5e81ac
    [191, 97, 106],   # nord11 #bf616a
    [208, 135, 112],  # nord12 #d08770
    [235, 203, 139],  # nord13 #ebcb8b
    [163, 190, 140],  # nord14 #a3be8c
    [180, 142, 173],  # nord15 #b48ead
], dtype=np.uint8)


def _gaussian_1d_kernel(sigma: float) -> np.ndarray:
    radius = max(1, int(math.ceil(3.0 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float32)
    k = np.exp(-0.5 * (x / sigma) ** 2)
    return k / k.sum()


def _gaussian_blur_2d(arr: np.ndarray, sigma: float) -> np.ndarray:
    if sigma < 0.2:
        return arr.astype(np.float32)
    # Downsample 4x for large sigmas for speed without losing smoothness
    if sigma > 8.0:
        h, w = arr.shape[:2]
        sh, sw = max(1, h // 4), max(1, w // 4)
        small = np.array(
            Image.fromarray(arr.astype(np.float32), mode='F').resize((sw, sh), Image.Resampling.BILINEAR),
            dtype=np.float32,
        )
        blurred_small = _gaussian_blur_2d(small, sigma / 4.0)
        return np.array(
            Image.fromarray(blurred_small, mode='F').resize((w, h), Image.Resampling.BILINEAR),
            dtype=np.float32,
        )

    k = _gaussian_1d_kernel(sigma)
    r = len(k) // 2
    padded_y = np.pad(arr, ((r, r), (0, 0)), mode='edge')
    out_y = np.zeros_like(arr, dtype=np.float32)
    for i, w_k in enumerate(k):
        out_y += w_k * padded_y[i:i + arr.shape[0], :]
    padded_x = np.pad(out_y, ((0, 0), (r, r)), mode='edge')
    out = np.zeros_like(arr, dtype=np.float32)
    for i, w_k in enumerate(k):
        out += w_k * padded_x[:, i:i + arr.shape[1]]
    return out


def masked_blur(field: np.ndarray, mask: np.ndarray, sigma: float) -> np.ndarray:
    """Normalized Gaussian blur restricted to `mask` (prevents bleeding across skyline)."""
    m = mask.astype(np.float32)
    den = np.maximum(_gaussian_blur_2d(m, sigma), 1e-4)
    if field.ndim == 2:
        return _gaussian_blur_2d(field.astype(np.float32) * m, sigma) / den
    channels = [
        _gaussian_blur_2d(field[:, :, c].astype(np.float32) * m, sigma) / den
        for c in range(field.shape[2])
    ]
    return np.stack(channels, axis=2)


def _erode_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    """Fast binary erosion using box sum."""
    out = mask.copy()
    for _ in range(radius):
        p = np.pad(out, 1, mode='edge')
        out = (
            p[:-2, 1:-1] & p[2:, 1:-1] &
            p[1:-1, :-2] & p[1:-1, 2:] &
            p[1:-1, 1:-1]
        )
    return out


def _dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    """Fast binary dilation using box neighbors."""
    out = mask.copy()
    for _ in range(radius):
        p = np.pad(out, 1, mode='edge')
        out = (
            p[:-2, 1:-1] | p[2:, 1:-1] |
            p[1:-1, :-2] | p[1:-1, 2:] |
            p[1:-1, 1:-1]
        )
    return out


def _connected_to_bottom(mask: np.ndarray, x_min: int = 0, y_min: int = 0) -> np.ndarray:
    """Return subset of `mask` (within x>=x_min, y>=y_min) 4-connected to bottom row."""
    h, w = mask.shape
    out = np.zeros_like(mask, dtype=bool)
    q = deque()
    for x in range(x_min, w):
        if mask[h - 1, x]:
            out[h - 1, x] = True
            q.append((h - 1, x))
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if y_min <= ny < h and x_min <= nx < w and not out[ny, nx] and mask[ny, nx]:
                out[ny, nx] = True
                q.append((ny, nx))
    return out


def build_scene_layers(arr: np.ndarray):
    """Extract clean semantic layers from wallpaper.png."""
    h, w, _ = arr.shape
    r = arr[:, :, 0].astype(np.int32)
    g = arr[:, :, 1].astype(np.int32)
    b = arr[:, :, 2].astype(np.int32)

    is_warm = (r - b) > 25
    is_bright = (r > 200) & (g > 180)
    is_red = (r == 191) & (g == 97) & (b == 106)
    is_orange = (r == 208) & (g == 135) & (b == 112)
    is_yellow = (r == 235) & (g == 203) & (b == 139)
    is_white = (r >= 216) & (g >= 222) & (b >= 233)

    arr_f = arr.astype(np.float32) / 255.0
    luma_raw = 0.2126 * arr_f[:, :, 0] + 0.7152 * arr_f[:, :, 1] + 0.0722 * arr_f[:, :, 2]

    city = np.zeros((h, w), dtype=bool)

    # 1. Leftmost foreground structures (x=0..302), matched precisely to wallpaper.png
    for x in range(0, 302):
        if x < 32:
            y_top = 854
        elif x < 44:
            y_top = 856
        elif x < 131:
            y_top = 834
        elif x < 153:
            y_top = 810
        elif x < 275:
            y_top = 834
        else:
            y_top = int(round(834 + (x - 275) * (8.0 / 27.0)))
        city[y_top:, x] = True

    # 2. Tall left office building (x=302..615)
    #    Roof runs (302, 589) -> (548, 591) -> (595, 600) -> (615, 612), right wall at x=615
    for x in range(302, 616):
        if x <= 548:
            y_top = int(round(589 + (x - 302) * (2.0 / 246.0)))
        elif x <= 595:
            y_top = int(round(591 + (x - 548) * (9.0 / 47.0)))
        else:
            y_top = int(round(600 + (x - 595) * (12.0 / 20.0)))
        city[y_top:, x] = True

    # 3. Docomo tower silhouette (exact polygon bounds with sloped setbacks & 3 right fins)
    tower_mask = np.zeros((h, w), dtype=bool)
    # Spire tip beacon (103..117) and main mast (133..210)
    tower_mask[103:118, 1493:1498] = True
    tower_mask[133:210, 1495:1498] = True
    tower_mask[211:213, 1478:1498] = True
    for y in range(210, 800):
        if y < 278:
            xl = 1485
            xr = int(round(1500 + (y - 210) * (11.0 / 6.0))) if y < 216 else 1511
        elif y < 332:
            xl = 1466
            xr = int(round(1512 + (y - 278) * (18.0 / 12.0))) if y < 290 else 1530
        elif y < 386:
            xl = int(round(1466 - (y - 332) * (21.0 / 4.0))) if y < 336 else 1445
            xr = int(round(1526 + (y - 332) * (20.0 / 12.0))) if y < 344 else 1546
        elif y < 476:
            xl = 1434 if y < 402 else 1432
            xr = int(round(1546 + (y - 386) * (19.0 / 18.0))) if y < 404 else 1565
        elif y < 540:
            xl = int(round(1424 - (y - 476) * (4.0 / 64.0)))
            if y < 488:
                xr = int(round(1564 - (y - 476) * (6.0 / 12.0)))
            elif y < 496:
                xr = int(round(1558 + (y - 488) * (16.0 / 8.0)))
            elif y < 504:
                xr = int(round(1574 + (y - 496) * (12.0 / 8.0)))
            else:
                xr = 1586
        else:
            xl = int(round(1420 - (y - 540) * (15.0 / 260.0)))
            xr = int(round(1586 + (y - 540) * (6.0 / 260.0)))
        tower_mask[y, xl:xr + 1] = True
    city |= tower_mask

    # 4. Remaining skyline (x=616..2048): flood-fill open sky from y=0
    warm_blur = _gaussian_blur_2d(is_warm.astype(np.float32), sigma=2.0)

    traversable = np.zeros((h, w), dtype=bool)
    traversable[:, 616:] = is_warm[:, 616:] | (warm_blur[:, 616:] > 0.11)
    traversable[:615, 616:] = True
    traversable[:, 616:] &= (~tower_mask[:, 616:])
    traversable[885:, :] = False

    visited = np.zeros((h, w), dtype=bool)
    q = deque()
    for x in range(616, w):
        if traversable[0, x]:
            visited[0, x] = True
            q.append((0, x))
    while q:
        cy, cx = q.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 616 <= nx < w and not visited[ny, nx] and traversable[ny, nx]:
                visited[ny, nx] = True
                q.append((ny, nx))

    # Keep only solid city components connected to the bottom edge (prevents floating cloud islands)
    city_right = _connected_to_bottom(~visited, x_min=616, y_min=550)
    city[:, 616:] |= city_right[:, 616:]

    # Refine right-side foliage/trees (x >= 1650, y >= 705) to 1px precision
    tree_dark = (~is_warm) & (luma_raw < 0.36)
    tree_connected = _connected_to_bottom(tree_dark, x_min=1650, y_min=705)
    city[705:, 1650:] |= tree_connected[705:, 1650:]

    # Close tiny enclosed 1-2px sky holes inside right-side foliage
    foliage_closed = _erode_mask(_dilate_mask(city[705:, 1650:], radius=2), radius=2)
    city[705:, 1650:] |= foliage_closed

    sky_mask = ~city

    # 5. Tower rim highlight mask (strictly inside tower_mask right bevel/spire)
    tower_rim = np.zeros((h, w), dtype=np.float32)
    rim_x_min = np.full(h, w, dtype=np.int32)
    rim_x_min[103:210] = 1495
    rim_x_min[210:278] = 1498
    rim_x_min[278:332] = 1502
    rim_x_min[332:386] = 1510
    rim_x_min[386:476] = 1525
    rim_x_min[476:670] = 1540
    xx_int = np.arange(w)[None, :]
    rim_zone = tower_mask & (xx_int >= rim_x_min[:, None])
    rim_hits = rim_zone & (is_bright | is_orange | is_white)
    tower_rim = _gaussian_blur_2d(rim_hits.astype(np.float32), sigma=0.8) * tower_mask.astype(np.float32)

    # 6. Crisp windows & aviation beacons inside city (zero foliage/sky leaks)
    city_eroded = _erode_mask(city, radius=5)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)

    tower_upper_rim = np.zeros((h, w), dtype=bool)
    tower_upper_rim[100:540, 1470:1588] = True

    # Detect crisp 1-3px warning-light cores surrounded by red halo (avoid turning 20px red halos solid)
    red_density = _gaussian_blur_2d(is_red.astype(np.float32), sigma=4.0)
    bright_core = is_yellow | is_white | is_orange
    in_signage_grid = (yy >= 775) & (yy <= 825) & (xx >= 1210) & (xx <= 1250)
    in_building_zone = xx < 1630

    beacon_raw = (
        city_eroded & bright_core & (red_density > 0.10) &
        (~tower_upper_rim) & (~in_signage_grid) & in_building_zone
    )

    # Explicit crisp rooftop/spire aviation beacons (1-2px radius)
    explicit_beacons = [
        (109, 1495, 2),   # Docomo spire tip
        (194, 1497, 2),   # Docomo mid-spire
        (591, 303, 2),    # Left tower left corner
        (595, 585, 2),    # Left tower right bevel
        (602, 615, 2),    # Left tower lower right shoulder
        (632, 765, 2),    # Mid-left rooftop
        (647, 662, 2),    # Mid-left twin tower roof
        (656, 1311, 2),   # Mid-right tower mast
        (655, 1345, 2),   # Mid-right tower right mast
        (684, 800, 2),    # Mid-left antenna
        (700, 719, 2),    # Mid-left saddle light
        (701, 793, 2),    # Mid-left ledge
        (732, 694, 2),    # Left-mid facade light
    ]
    for by, bx, rad in explicit_beacons:
        y0, y1 = max(0, by - rad), min(h, by + rad + 1)
        x0, x1 = max(0, bx - rad), min(w, bx + rad + 1)
        local_hit = bright_core[y0:y1, x0:x1] | is_red[y0:y1, x0:x1]
        if not np.any(local_hit):
            beacon_raw[by, bx] = True
        else:
            beacon_raw[y0:y1, x0:x1] |= bright_core[y0:y1, x0:x1]

    bcn_dilated = _dilate_mask(beacon_raw, radius=2)
    window_raw = (
        city_eroded & bright_core & (~tower_upper_rim) & (~bcn_dilated) & in_building_zone
    )

    win_glow = _gaussian_blur_2d(window_raw.astype(np.float32), sigma=1.8)
    bcn_glow = _gaussian_blur_2d(beacon_raw.astype(np.float32), sigma=1.8)

    # 7. Continuous sky & cloud decomposition
    sky_smooth = masked_blur(arr_f, sky_mask, sigma=2.4)
    sky_macro = masked_blur(sky_smooth, sky_mask, sigma=56.0)

    luma_s = 0.2126 * sky_smooth[:, :, 0] + 0.7152 * sky_smooth[:, :, 1] + 0.0722 * sky_smooth[:, :, 2]
    luma_m = 0.2126 * sky_macro[:, :, 0] + 0.7152 * sky_macro[:, :, 1] + 0.0722 * sky_macro[:, :, 2]

    spire_dist = np.sqrt(((xx - 1515.0) / 42.0) ** 2 + ((yy - 255.0) / 125.0) ** 2)
    spire_suppress = np.clip((spire_dist - 0.6) / 0.9, 0.0, 1.0)

    delta_l = luma_s - luma_m
    cloud_dark = np.clip(-delta_l / 0.16, 0.0, 1.0)
    cloud_wisp = np.clip((delta_l - 0.006) / 0.085, 0.0, 1.0) * spire_suppress

    is_cool_cloud = sky_mask & (~is_warm) & (r + g + b > 46 + 52 + 64 + 8)
    cool_cloud_f = masked_blur(is_cool_cloud.astype(np.float32), sky_mask, sigma=2.2)
    cloud_wisp = np.clip(np.maximum(cloud_wisp, cool_cloud_f * 0.68), 0.0, 1.0)

    cloud_density = masked_blur(
        np.clip(np.maximum(cloud_dark * 0.90, cloud_wisp * 0.80), 0.0, 1.0),
        sky_mask,
        sigma=1.6,
    )
    cloud_lit = masked_blur(
        np.clip(cloud_wisp * 1.0 + np.clip(delta_l / 0.12, 0.0, 1.0) * 0.55, 0.0, 1.0) * spire_suppress,
        sky_mask,
        sigma=1.6,
    )

    # 8. City architectural shading (inpaint facade under windows/beacons & red halos)
    light_suppress = _dilate_mask(window_raw, radius=3) | _dilate_mask(beacon_raw, radius=10) | (is_red & city)
    facade_valid = city & (~light_suppress)
    city_smooth = masked_blur(arr_f, facade_valid, sigma=1.8)
    bg_f = np.array([46.0 / 255.0, 52.0 / 255.0, 64.0 / 255.0], dtype=np.float32)
    city_luma = 0.2126 * city_smooth[:, :, 0] + 0.7152 * city_smooth[:, :, 1] + 0.0722 * city_smooth[:, :, 2]
    bg_luma = 0.2126 * bg_f[0] + 0.7152 * bg_f[1] + 0.0722 * bg_f[2]
    arch_detail = np.clip((city_luma - bg_luma) / 0.35, 0.0, 1.0)
    arch_detail *= (1.0 - np.clip(win_glow * 1.6 + bcn_glow * 1.6, 0.0, 1.0))

    # Deterministic starfield in upper clear night sky
    rng = np.random.default_rng(42)
    stars = np.zeros((h, w), dtype=np.float32)
    n_stars = 380
    sx = rng.integers(0, w, size=n_stars)
    sy = rng.integers(0, int(h * 0.62), size=n_stars)
    sb = rng.uniform(0.35, 1.0, size=n_stars)
    for px, py, pb in zip(sx, sy, sb):
        if sky_mask[py, px]:
            stars[py, px] = pb
            if pb > 0.82 and px + 1 < w and py + 1 < h:
                stars[py, px + 1] = pb * 0.4
                stars[py + 1, px] = pb * 0.4
    star_vis = np.clip(1.0 - cloud_density * 1.6, 0.0, 1.0) * np.clip(1.0 - (yy / (h * 0.65)), 0.0, 1.0)
    stars *= star_vis

    return {
        'orig': arr_f,
        'orig_u8': arr,
        'city': city,
        'sky': sky_mask,
        'tower_rim': tower_rim,
        'win_core': window_raw.astype(np.float32),
        'win_glow': win_glow,
        'bcn_core': beacon_raw.astype(np.float32),
        'bcn_glow': bcn_glow,
        'cloud_density': cloud_density,
        'cloud_lit': cloud_lit,
        'arch_detail': arch_detail,
        'stars': stars,
    }


def sample_timeline(keyframes, hour: float):
    """Cyclic smoothstep interpolation over 24h keyframes [(hour, value), ...]."""
    hour = hour % 24.0
    n = len(keyframes)
    for i in range(n):
        h0, v0 = keyframes[i]
        h1, v1 = keyframes[(i + 1) % n]
        span = (h1 - h0) % 24.0
        if span == 0:
            continue
        dist = (hour - h0) % 24.0
        if dist <= span:
            u = dist / span
            u = u * u * (3.0 - 2.0 * u)
            return v0 * (1.0 - u) + v1 * u
    return keyframes[0][1]


def rgb(hex_str: str) -> np.ndarray:
    hex_str = hex_str.lstrip('#')
    return np.array([int(hex_str[i:i+2], 16) / 255.0 for i in (0, 2, 4)], dtype=np.float32)


ZENITH_KEYS = [
    (0.0,  rgb('#181c24')),
    (4.5,  rgb('#1d222d')),
    (5.8,  rgb('#2e3440')),
    (7.0,  rgb('#4c678c')),
    (9.0,  rgb('#5e81ac')),
    (12.5, rgb('#547aa8')),
    (16.0, rgb('#5e81ac')),
    (17.5, rgb('#3b4252')),
    (18.5, rgb('#2e3440')),
    (19.5, rgb('#252a36')),
    (21.0, rgb('#1b2029')),
]

MID_SKY_KEYS = [
    (0.0,  rgb('#212631')),
    (4.5,  rgb('#29303f')),
    (5.8,  rgb('#4c566a')),
    (7.0,  rgb('#81a1c1')),
    (9.0,  rgb('#81a1c1')),
    (12.5, rgb('#88c0d0')),
    (16.0, rgb('#81a1c1')),
    (17.5, rgb('#7a5b6a')),
    (18.5, rgb('#563e4b')),
    (19.5, rgb('#363c4b')),
    (21.0, rgb('#242a36')),
]

HORIZON_KEYS = [
    (0.0,  rgb('#29303d')),
    (4.5,  rgb('#363d4f')),
    (5.8,  rgb('#6e5568')),
    (6.7,  rgb('#c98570')),
    (8.0,  rgb('#a4c9cf')),
    (12.5, rgb('#b8d6dc')),
    (16.0, rgb('#aecad1')),
    (17.5, rgb('#b8856d')),
    (18.5, rgb('#5c4756')),
    (19.3, rgb('#3c394a')),
    (20.5, rgb('#2a303c')),
]

SUN_GLOW_KEYS = [
    (0.0,  rgb('#3b4252')),
    (4.8,  rgb('#5e5673')),
    (6.2,  rgb('#bf616a')),
    (7.0,  rgb('#ebcb8b')),
    (9.5,  rgb('#dce8ee')),
    (12.5, rgb('#e2edf2')),
    (16.5, rgb('#ebcb8b')),
    (18.5, rgb('#ebcb8b')),
    (19.4, rgb('#bf616a')),
    (20.5, rgb('#3b4252')),
]

CLOUD_LIT_KEYS = [
    (0.0,  rgb('#3b4252')),
    (4.5,  rgb('#434c5e')),
    (6.0,  rgb('#9e7c99')),
    (6.8,  rgb('#ebcb8b')),
    (8.5,  rgb('#e5e9f0')),
    (12.5, rgb('#eceff4')),
    (16.2, rgb('#d8dee9')),
    (17.4, rgb('#b87872')),  # transition gracefully into backlit sunset rim
    (18.5, rgb('#bf616a')),
    (19.3, rgb('#7a4b58')),
    (20.5, rgb('#3f4759')),
]

CLOUD_SHADE_KEYS = [
    (0.0,  rgb('#222732')),
    (4.5,  rgb('#2a303d')),
    (6.0,  rgb('#434c5e')),
    (7.0,  rgb('#768ca8')),
    (9.0,  rgb('#9ab4cc')),
    (12.5, rgb('#aec5d9')),
    (16.0, rgb('#8fa7bf')),
    (17.4, rgb('#4c4b5c')),  # dark dramatic cloud bodies at sunset
    (18.5, rgb('#2e3440')),
    (19.5, rgb('#2a303c')),
    (21.0, rgb('#242934')),
]

CITY_BASE_KEYS = [
    (0.0,  rgb('#181c24')),
    (5.0,  rgb('#1e232d')),
    (6.5,  rgb('#2a3140')),
    (9.0,  rgb('#353f52')),
    (12.5, rgb('#3b465a')),
    (16.0, rgb('#343e4f')),
    (18.5, rgb('#2e3440')),
    (20.0, rgb('#202530')),
]

CITY_FACE_KEYS = [
    (0.0,  rgb('#2a3140')),
    (5.5,  rgb('#3b4252')),
    (7.0,  rgb('#607591')),
    (12.5, rgb('#81a1c1')),
    (16.5, rgb('#6d85a3')),
    (18.5, rgb('#4c566a')),
    (20.0, rgb('#303847')),
]

TOWER_RIM_KEYS = [
    (0.0,  rgb('#2d3442')),
    (5.5,  rgb('#434c5e')),
    (6.8,  rgb('#e8b89a')),
    (9.0,  rgb('#d8dee9')),
    (12.5, rgb('#eceff4')),
    (16.5, rgb('#ebcb8b')),
    (18.5, rgb('#ebcb8b')),
    (19.4, rgb('#bf616a')),
    (20.5, rgb('#323947')),
]

DAYLIGHT_KEYS = [
    (0.0, 0.0), (5.0, 0.02), (6.2, 0.35), (7.5, 0.72),
    (9.5, 0.95), (12.5, 1.0), (16.0, 0.92), (17.5, 0.65),
    (18.5, 0.32), (19.5, 0.08), (20.8, 0.0),
]

WINDOW_ON_KEYS = [
    (0.0, 0.88), (2.0, 0.60), (4.5, 0.45), (6.0, 0.35),
    (7.2, 0.0),  (17.2, 0.0), (18.2, 0.65), (18.8, 1.0),
    (21.5, 1.0), (23.0, 0.92),
]

BEACON_ON_KEYS = [
    (0.0, 1.0), (5.8, 1.0), (7.3, 0.0), (17.2, 0.0), (18.4, 1.0), (23.99, 1.0)
]

SUNSET_ORIG_BLEND_KEYS = [
    (0.0, 0.0), (17.7, 0.0), (18.25, 0.60), (18.5, 1.0), (18.75, 0.60), (19.3, 0.0)
]


def floyd_steinberg_nord(rgb_float: np.ndarray, dither_noise: np.ndarray = None) -> Image.Image:
    """Quantize an RGB [0..1] float array to the Nord-extended palette with Floyd-Steinberg dithering."""
    pal_img = Image.new('P', (1, 1))
    pad_color = NORD_PALETTE[2].tolist()  # #2e3440
    n_pad = 256 - len(NORD_PALETTE)
    flat_pal = NORD_PALETTE.flatten().tolist() + pad_color * n_pad
    pal_img.putpalette(flat_pal)
    arr = rgb_float
    if dither_noise is not None:
        arr = arr + dither_noise
    src = Image.fromarray(np.clip(arr * 255.0, 0, 255).astype(np.uint8), mode='RGB')
    q = src.quantize(palette=pal_img, dither=Image.Dither.FLOYDSTEINBERG)
    return q.convert('RGB')


def render_frame(layers: dict, hour: float, dither: bool = True, dither_noise: np.ndarray = None) -> Image.Image:
    orig_blend = float(sample_timeline(SUNSET_ORIG_BLEND_KEYS, hour))
    if orig_blend >= 0.999:
        return Image.fromarray(layers['orig_u8'], mode='RGB')

    h, w, _ = layers['orig'].shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = xx / float(w)
    ny = yy / float(h)

    zenith = sample_timeline(ZENITH_KEYS, hour)
    mid_sky = sample_timeline(MID_SKY_KEYS, hour)
    horizon = sample_timeline(HORIZON_KEYS, hour)
    sun_glow_col = sample_timeline(SUN_GLOW_KEYS, hour)
    cloud_lit_col = sample_timeline(CLOUD_LIT_KEYS, hour)
    cloud_shade_col = sample_timeline(CLOUD_SHADE_KEYS, hour)
    city_base_col = sample_timeline(CITY_BASE_KEYS, hour)
    city_face_col = sample_timeline(CITY_FACE_KEYS, hour)
    tower_rim_col = sample_timeline(TOWER_RIM_KEYS, hour)

    daylight = float(sample_timeline(DAYLIGHT_KEYS, hour))
    win_on = float(sample_timeline(WINDOW_ON_KEYS, hour))
    bcn_on = float(sample_timeline(BEACON_ON_KEYS, hour))

    # --- 1. Sky gradient + solar glow ---
    v_sky = np.clip(ny / 0.75, 0.0, 1.0)
    upper_mask = v_sky < 0.52
    t_up = np.clip(v_sky / 0.52, 0.0, 1.0)[:, :, None]
    t_lo = np.clip((v_sky - 0.52) / 0.48, 0.0, 1.0)[:, :, None]
    sky_up = zenith[None, None, :] * (1.0 - t_up) + mid_sky[None, None, :] * t_up
    sky_lo = mid_sky[None, None, :] * (1.0 - t_lo) + horizon[None, None, :] * t_lo
    sky_bg = np.where(upper_mask[:, :, None], sky_up, sky_lo)

    # Suppress upper-left solar glow bleed near zenith at dusk/sunset to keep #2e3440 clean
    zenith_suppress = np.clip((ny - 0.06) / 0.28, 0.0, 1.0) if hour >= 16.5 else 1.0

    if 5.3 <= hour <= 20.0:
        solar_t = (hour - 6.0) / 12.5
        sun_x = 0.14 + 0.84 * np.clip(solar_t, -0.08, 1.08)
        sun_y = 0.68 - 0.50 * math.sin(math.pi * np.clip(solar_t, 0.0, 1.0))
        dx = (nx - sun_x) * (w / float(h))
        dy = ny - sun_y
        dist = np.sqrt(dx * dx + dy * dy)
        broad_glow = np.exp(-dist * 1.35) * (0.20 + 0.26 * (1.0 - daylight * 0.4)) * zenith_suppress
        horizon_glow = np.exp(-dist * 3.2) * (0.36 * (1.0 - 0.72 * daylight))
        sun_disc = np.exp(-(dist / 0.085) ** 2) * (0.24 * daylight)
        glow_amt = np.clip(broad_glow + horizon_glow + sun_disc, 0.0, 0.78)[:, :, None]
        sky_bg = sky_bg * (1.0 - glow_amt) + sun_glow_col[None, None, :] * glow_amt

    if 5.5 <= hour <= 7.8:
        w_rise = math.sin(math.pi * (hour - 5.5) / 2.3)
        east_grad = np.clip((1.0 - nx * 0.75) * (ny / 0.75) ** 1.4, 0.0, 1.0)[:, :, None]
        sky_bg = sky_bg * (1.0 - 0.45 * w_rise * east_grad) + sun_glow_col[None, None, :] * (0.45 * w_rise * east_grad)
    elif 16.5 <= hour <= 20.0:
        w_set = math.sin(math.pi * (hour - 16.5) / 3.5)
        west_grad = np.clip((nx ** 1.45) * (ny / 0.75) ** 1.25, 0.0, 1.0)[:, :, None]
        set_col = rgb('#d08770') * (1.0 - 0.5 * w_set) + rgb('#ebcb8b') * (0.5 * w_set)
        if hour > 18.8:
            fade = np.clip((hour - 18.8) / 1.2, 0.0, 1.0)
            set_col = set_col * (1.0 - fade) + rgb('#bf616a') * fade
        sky_bg = sky_bg * (1.0 - 0.65 * w_set * west_grad) + set_col[None, None, :] * (0.65 * w_set * west_grad)

    star_strength = np.clip((0.18 - daylight) / 0.18, 0.0, 1.0)
    if star_strength > 0.01:
        star_col = rgb('#eceff4')[None, None, :]
        sky_bg = np.clip(sky_bg + layers['stars'][:, :, None] * star_strength * 0.75 * star_col, 0.0, 1.0)

    # --- 2. Clouds ---
    cd = layers['cloud_density'][:, :, None]
    cl = layers['cloud_lit'][:, :, None]
    cloud_col = cloud_shade_col[None, None, :] * (1.0 - cl * 0.82) + cloud_lit_col[None, None, :] * (cl * 0.82)
    cloud_alpha = np.clip(cd * (0.50 + 0.35 * daylight) + cl * 0.28, 0.0, 0.90)
    sky_final = sky_bg * (1.0 - cloud_alpha) + cloud_col * cloud_alpha

    # --- 3. City, tower & foliage ---
    arch = layers['arch_detail'][:, :, None]
    city_col = city_base_col[None, None, :] * (1.0 - arch) + city_face_col[None, None, :] * arch

    haze_y = np.clip(1.0 - (ny - 0.50) / 0.42, 0.0, 1.0)[:, :, None]
    haze_amt = daylight * 0.16 * haze_y
    city_col = city_col * (1.0 - haze_amt) + horizon[None, None, :] * haze_amt

    rim = layers['tower_rim'][:, :, None]
    # Stronger sunlit right-face rim in afternoon/sunset, gentler in morning/night
    afternoon_factor = np.clip((hour - 10.5) / 5.0, 0.25, 1.0) if hour < 19.5 else 0.25
    rim_strength = 0.16 + 0.74 * max(daylight * afternoon_factor, 0.65 if 17.5 <= hour <= 19.2 else 0.0)
    city_col = city_col * (1.0 - rim * rim_strength) + tower_rim_col[None, None, :] * (rim * rim_strength)

    if win_on > 0.01:
        win_col = rgb('#ebcb8b')[None, None, :]
        wg = layers['win_glow'][:, :, None] * win_on * 0.42
        wc = layers['win_core'][:, :, None] * win_on
        city_col = np.clip(city_col + wg * rgb('#d08770')[None, None, :] * 0.40, 0.0, 1.0)
        city_col = city_col * (1.0 - wc) + win_col * wc

    if bcn_on > 0.01:
        bcn_col = rgb('#bf616a')[None, None, :]
        bcn_core_col = rgb('#ebcb8b')[None, None, :] * 0.35 + bcn_col * 0.65
        bg_halo = layers['bcn_glow'][:, :, None] * bcn_on * 0.50
        bc = layers['bcn_core'][:, :, None] * bcn_on
        city_col = np.clip(city_col + bg_halo * bcn_col * 0.55, 0.0, 1.0)
        city_col = city_col * (1.0 - bc) + bcn_core_col * bc

    city_m = layers['city'][:, :, None].astype(np.float32)
    out = sky_final * (1.0 - city_m) + city_col * city_m

    if orig_blend > 0.01:
        out = out * (1.0 - orig_blend) + layers['orig'] * orig_blend

    if dither:
        noise = None
        if dither_noise is not None:
            noise_scale = 1.0 if orig_blend < 0.75 else max(0.0, (1.0 - orig_blend) / 0.25)
            noise = dither_noise * (1.0 - city_m) * noise_scale
        return floyd_steinberg_nord(out, dither_noise=noise)
    return Image.fromarray(np.clip(out * 255.0, 0, 255).astype(np.uint8), mode='RGB')


_WORKER_LAYERS = None
_WORKER_NOISE = None
_WORKER_OUT_DIR = None
_WORKER_DITHER = True


def _init_worker(layers, dither_noise, out_dir_str, dither):
    global _WORKER_LAYERS, _WORKER_NOISE, _WORKER_OUT_DIR, _WORKER_DITHER
    _WORKER_LAYERS = layers
    _WORKER_NOISE = dither_noise
    _WORKER_OUT_DIR = Path(out_dir_str)
    _WORKER_DITHER = dither


def _render_and_save(idx: int) -> str:
    total_min = idx * 10
    hh = total_min // 60
    mm = total_min % 60
    hour = total_min / 60.0
    frame = render_frame(_WORKER_LAYERS, hour, dither=_WORKER_DITHER, dither_noise=_WORKER_NOISE)
    out_path = _WORKER_OUT_DIR / f'{hh:02d}-{mm:02d}.png'
    frame.save(out_path, compress_level=6)
    return out_path.name


def generate_all(src_path: Path, out_dir: Path, dither: bool = True, workers: int = 8):
    t0 = time.time()
    out_dir.mkdir(parents=True, exist_ok=True)
    img = Image.open(src_path).convert('RGB')
    arr = np.array(img)
    layers = build_scene_layers(arr)
    print(f'Extracted scene layers in {time.time() - t0:.2f}s')

    h, w, _ = arr.shape
    rng = np.random.default_rng(12345)
    # Triangular-PDF noise breaks radial Floyd-Steinberg contour arcs smoothly
    dither_noise = (
        rng.uniform(-0.017, 0.017, size=(h, w, 1)).astype(np.float32) +
        rng.uniform(-0.017, 0.017, size=(h, w, 1)).astype(np.float32)
    )

    with ProcessPoolExecutor(
        max_workers=workers,
        initializer=_init_worker,
        initargs=(layers, dither_noise, str(out_dir), dither),
    ) as pool:
        for done_idx, _name in enumerate(pool.map(_render_and_save, range(144)), start=1):
            if done_idx % 36 == 0:
                print(f'  [{done_idx}/144] done ({time.time() - t0:.1f}s)')

    print(f'Done: generated 144 images in {out_dir} in {time.time() - t0:.1f}s')


if __name__ == '__main__':
    repo_root = Path(__file__).resolve().parent.parent
    src = repo_root / 'wallpaper.png'
    out = repo_root / 'wallpapers' / 'tokyo-nord'
    generate_all(src, out, dither=True)

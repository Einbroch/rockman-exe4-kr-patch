"""Title screen logo replaced with the user's Korean logo art.

The logo is drawn in BG1 of the title screen together with the background: an
8bpp layer whose tiles come from one LZ77 blob (a size word, (bytes << 8), then
the tiles for VRAM 0x0000) and whose map is 32x20 raw entries in ROM. So the
art is composited, not swapped:

  1. decode the layer (256x160 palette indices) from the stock blob and map;
  2. find the old logo: its dark outer keyline closed and filled, minus the
     background indices seen outside it on the same row (the same rule that
     extracted logo/rockman_exe4_<variant>_logo.png);
  3. erase it: each logo pixel takes the nearest non-logo pixel of its row;
  4. place the art over the old logo's box (same size, or scaled to fit) and
     map every opaque pixel to the nearest colour among the indices the old
     logo used, from the full-brightness title palette;
  5. re-cut the 32x20 cells into de-duplicated tiles (BG0 starts at VRAM
     0x8000, so at most 512), write the map in place, and append the tile
     blob (VRAM-safe LZ77, no distance-1 references) with its size word;
     the one pointer that names the blob is moved.
"""
import json
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

from analyze_project import sha
from verify_tpi_index import lz77_decompress

SPEC = 'tools/specs/exe4_title_logo_v1.json'
COLS, ROWS = 32, 20


def lz77_vram_safe(raw):
    """GBA LZ77 (type 0x10) with every back-reference at distance >= 2."""
    out = bytearray(b'\x10' + len(raw).to_bytes(3, 'little'))
    heads = {}
    i, n = 0, len(raw)

    def insert(q):
        if q + 3 <= n:
            heads.setdefault(raw[q:q + 3], deque(maxlen=64)).appendleft(q)

    while i < n:
        flag_at = len(out)
        out.append(0)
        flags = 0
        for bit in range(8):
            if i >= n:
                break
            best_len, best_disp = 0, 0
            for j in heads.get(raw[i:i + 3], ()):
                disp = i - j
                if disp < 2:
                    continue
                if disp > 0x1000:
                    break
                k = 0
                while k < 18 and i + k < n and raw[j + k] == raw[i + k]:
                    k += 1
                if k > best_len:
                    best_len, best_disp = k, disp
                    if k == 18:
                        break
            if best_len >= 3:
                flags |= 0x80 >> bit
                out.append(((best_len - 3) << 4) | ((best_disp - 1) >> 8))
                out.append((best_disp - 1) & 0xFF)
                for q in range(i, i + best_len):
                    insert(q)
                i += best_len
            else:
                out.append(raw[i])
                insert(i)
                i += 1
        out[flag_at] = flags
    while len(out) % 4:
        out.append(0)
    return bytes(out)


def rgb_of(c):
    return tuple(((c >> k & 31) << 3) | ((c >> k & 31) >> 2) for k in (0, 5, 10))


def build(p, key, rom, appended):
    s = json.loads((p / SPEC).read_text(encoding='utf-8'))
    prof = s['profiles'][key]
    if sha(rom) != prof['source_sha256']:
        raise ValueError('title logo source drift')
    if int.from_bytes(rom[prof['blob_ref']:prof['blob_ref'] + 4], 'little') != 0x08000000 + prof['blob']:
        raise ValueError('title logo blob pointer drift')
    data, _ = lz77_decompress(rom, prof['blob'])
    head = int.from_bytes(data[:4], 'little')
    if head & 0xFF or head >> 8 != len(data):
        raise ValueError('title logo blob header drift')
    tiles = data[4:]
    cells = [int.from_bytes(rom[prof['map'] + 2 * i:prof['map'] + 2 * i + 2], 'little') for i in range(COLS * ROWS)]
    if any(e & 0xFC00 for e in cells) or any((e & 0x3FF) * 64 >= len(tiles) for e in cells):
        raise ValueError('title logo map has flips, palette bits or tiles outside the blob')
    pal = [rgb_of(c) for c in prof['bg_palette_bgr555']]

    W, H = COLS * 8, ROWS * 8
    idx = np.zeros((H, W), dtype=np.int32)
    for c, e in enumerate(cells):
        t = (e & 0x3FF) * 64
        cx, cy = c % COLS, c // COLS
        idx[cy * 8:cy * 8 + 8, cx * 8:cx * 8 + 8] = np.frombuffer(tiles[t:t + 64], dtype=np.uint8).reshape(8, 8)
    vis = idx[:160, :240]
    rgb = np.array([pal[i] for i in range(256)])[vis]
    black = (rgb.max(axis=2) < 128) & (vis != 0)
    mask = ndi.binary_fill_holes(black)
    for y in range(160):
        mask[y] &= ~np.isin(vis[y], list(set(vis[y, ~mask[y]])))
    ys, xs = np.nonzero(mask)
    box = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    allowed = sorted(set(vis[mask].tolist()) - {0})

    new = idx.copy()
    for y in range(160):
        keep = np.nonzero(~mask[y])[0]
        for x in np.nonzero(mask[y])[0]:
            new[y, x] = vis[y, keep[np.abs(keep - x).argmin()]]

    art_path = p / s['art'][key]
    art = Image.open(art_path).convert('RGBA')
    bw, bh = box[2] - box[0], box[3] - box[1]
    # Art made at the old logo's exact size is placed as drawn; anything else
    # is trimmed to its ink and scaled into the box.
    if art.size != (bw, bh):
        art = art.crop(art.getbbox())
        k = min(bw / art.width, bh / art.height)
        art = art.resize((max(1, round(art.width * k)), max(1, round(art.height * k))), Image.LANCZOS)
    ox = box[0] + (bw - art.width) // 2
    oy = box[1] + (bh - art.height) // 2
    a = np.asarray(art)
    prgb = np.array([pal[i] for i in allowed])
    cache = {}
    for y in range(art.height):
        for x in range(art.width):
            r, g, b, al = (int(v) for v in a[y, x])
            if al < s['alpha']:
                continue
            if (r, g, b) not in cache:
                d = (prgb[:, 0] - r) ** 2 * 3 + (prgb[:, 1] - g) ** 2 * 4 + (prgb[:, 2] - b) ** 2 * 2
                cache[(r, g, b)] = allowed[int(d.argmin())]
            new[oy + y, ox + x] = cache[(r, g, b)]

    store, order, out_map = {}, [], []
    for cy in range(ROWS):
        for cx in range(COLS):
            block = bytes(new[cy * 8:cy * 8 + 8, cx * 8:cx * 8 + 8].astype(np.uint8).ravel())
            if block not in store:
                store[block] = len(order)
                order.append(block)
            out_map.append(store[block])
    if len(order) > s['max_tiles']:
        raise ValueError(f'title logo needs {len(order)} tiles; VRAM below BG0 holds {s["max_tiles"]}')
    raw = b''.join(order)
    payload = ((len(raw) + 4) << 8).to_bytes(4, 'little') + raw
    blob = lz77_vram_safe(payload)
    back, _ = lz77_decompress(blob, 0)
    if back != payload:
        raise ValueError('title logo LZ77 round trip failed')

    buf = bytearray(appended)
    buf.extend(b'\xff' * ((-len(buf)) % 4))
    at = len(rom) + len(buf)
    buf.extend(blob)
    writes = [(prof['blob_ref'], (0x08000000 + at).to_bytes(4, 'little'), 'title logo tile blob pointer -> Korean logo tiles'),
              (prof['map'], b''.join(t.to_bytes(2, 'little') for t in out_map), 'title logo BG1 map (Korean logo)')]
    layout = [{'name': 'title logo tiles (Korean logo, LZ77 with size word)', 'offset': at, 'size': len(blob), 'sha256': sha(blob)}]
    return bytes(buf), writes, layout, {
        'art': s['art'][key], 'art_sha256': sha(art_path.read_bytes()), 'box': box, 'placed': [ox, oy, art.width, art.height],
        'colours_allowed': len(allowed), 'tiles_before': len(tiles) // 64, 'tiles_after': len(order),
        'blob_bytes': len(blob), 'spec_sha256': sha((p / SPEC).read_bytes())}


def preview(p, key, rom, appended, out):
    """Render the new BG1 (first 240x160) for a visual check."""
    s = json.loads((p / SPEC).read_text(encoding='utf-8'))
    buf, writes, layout, meta = build(p, key, rom, appended)
    full = bytearray(rom) + buf
    for at, b, _ in writes:
        full[at:at + len(b)] = b
    prof = s['profiles'][key]
    ptr = int.from_bytes(full[prof['blob_ref']:prof['blob_ref'] + 4], 'little') & 0x1FFFFFF
    data, _ = lz77_decompress(bytes(full), ptr)
    tiles = data[4:]
    pal = [rgb_of(c) for c in prof['bg_palette_bgr555']]
    im = Image.new('RGB', (240, 160))
    px = im.load()
    for c in range(COLS * ROWS):
        e = int.from_bytes(full[prof['map'] + 2 * c:prof['map'] + 2 * c + 2], 'little') & 0x3FF
        cx, cy = c % COLS, c // COLS
        for y in range(8):
            for x in range(8):
                X, Y = cx * 8 + x, cy * 8 + y
                if X < 240 and Y < 160:
                    px[X, Y] = pal[tiles[e * 64 + y * 8 + x]]
    im.resize((720, 480), Image.NEAREST).save(out)
    return meta

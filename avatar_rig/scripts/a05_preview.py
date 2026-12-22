"""ADIM 5 – Katmanların toplu önizlemesi, birebir geri birleşme kanıtı ve hareket testi.
Çıktı: preview/layers_sheet.png, preview/recomposition.png, preview/motion_test.png
"""
from common import *

man = load_json(LAYERS / "manifest.json")
W, H = man["canvas"]["width"], man["canvas"]["height"]
src = read_source()
L = {e["name"]: load_png(LAYERS / e["file"]).astype(np.float32) for e in man["layers"]}
clip = {e["name"]: e["clip"] for e in man["layers"] if "clip" in e}
order = [e["name"] for e in man["layers"]]
u8 = lambda a: np.clip(np.round(a), 0, 255).astype(np.uint8)


def label(img, text):
    bar = np.full((26, img.shape[1], 3), 32, np.uint8)
    cv2.putText(bar, text, (6, 18), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (235, 235, 235), 1, cv2.LINE_AA)
    return np.vstack([bar, img])


def shift(layer, dx=0.0, dy=0.0, angle=0.0, pivot=(0, 0), scale=1.0):
    """Katmanı (çarpılmış alfa ile) öteler/döndürür."""
    m = cv2.getRotationMatrix2D(pivot, angle, scale)
    m[:, 2] += (dx, dy)
    pre = np.dstack([layer[..., :3] * layer[..., 3:] / 255, layer[..., 3]])
    out = cv2.warpAffine(pre, m, (W, H), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    a = np.clip(out[..., 3], 0, 255)
    return np.dstack([np.clip(out[..., :3] / np.maximum(a, 1e-3)[..., None] * 255, 0, 255), a])


def compose(layers, names=None):
    comp = layers["background"][..., :3].copy()
    for n in names or order[1:]:
        a = layers[n][..., 3] / 255
        if n in clip:
            a = a * layers[clip[n]][..., 3] / 255
        comp = over(layers[n][..., :3], a, comp)
    return comp


# --- 1) Katman sayfası: her katman kendi kutusunda, damalı zeminde ---
tiles = []
for e in man["layers"]:
    x0, y0, x1, y1 = e["bbox"]
    pad = 10
    x0, y0, x1, y1 = max(0, x0 - pad), max(0, y0 - pad), min(W, x1 + pad), min(H, y1 + pad)
    im = L[e["name"]][y0:y1, x0:x1]
    tile = over(im[..., :3], im[..., 3] / 255, checker(y1 - y0, x1 - x0, 8))
    s = min(420 / tile.shape[1], 420 / tile.shape[0])
    tile = u8(cv2.resize(tile, None, fx=s, fy=s, interpolation=cv2.INTER_AREA if s < 1 else cv2.INTER_CUBIC))
    canvas = np.full((420, 420, 3), 255, np.uint8)
    oy, ox = (420 - tile.shape[0]) // 2, (420 - tile.shape[1]) // 2
    canvas[oy:oy + tile.shape[0], ox:ox + tile.shape[1]] = tile
    tiles.append(label(canvas, f'{e["index"]:02d} {e["name"]}  {x1 - x0 - 2 * pad}x{y1 - y0 - 2 * pad}'))
while len(tiles) % 5:
    tiles.append(np.full_like(tiles[0], 255))
sheet = np.vstack([np.hstack([np.pad(t, ((4, 4), (4, 4), (0, 0)), constant_values=255) for t in tiles[i:i + 5]]) for i in range(0, len(tiles), 5)])
save_png(PREVIEW / "layers_sheet.png", sheet)

# --- 2) Geri birleşme kanıtı ---
recon = compose(L)
diff = np.abs(np.round(recon) - src.astype(np.float32)).max(-1)
heat = cv2.applyColorMap(u8(np.clip(diff * 40, 0, 255)), cv2.COLORMAP_INFERNO)
proof = np.hstack([label(src, "kaynak"), label(u8(recon), "katmanlar ust uste"), label(heat, "fark x40 (siyah = ayni)")])
save_png(PREVIEW / "recomposition.png", proof)
print(f"geri birleşme: ort {diff.mean():.4f}, ±1 içinde %{(diff <= 1).mean() * 100:.3f}")

# --- 3) Hareket testi: katmanlar oynatılınca altından temiz dolgu çıkıyor mu? ---
an = man["anchors"]
def variant(title, **moves):
    layers = dict(L)
    for name, kw in moves.items():
        layers[name] = shift(L[name], **kw)
    return title, compose(layers)

head_names = [n for n in order if n not in ("background", "body")]
pivot = tuple(an["head_pivot"])
tests = [
    ("notr (kaynakla ayni)", compose(L)),
    variant("bakis sola (iris -5 px)", iris_R=dict(dx=-5), iris_L=dict(dx=-5)),
    variant("bakis saga-yukari (iris +4, -2)", iris_R=dict(dx=4, dy=-2), iris_L=dict(dx=4, dy=-2)),
    variant("kaslar yukari (-7 px)", brow_R=dict(dy=-7), brow_L=dict(dy=-7)),
    variant("bas egik (4 derece) + yukari 8 px", **{n: dict(angle=4, pivot=pivot, dy=-8) for n in head_names}),
    variant("sac 6 px yukari / gozler-kas-dudak gizli", hair=dict(dy=-6)),
]
t5 = dict(L); 
for n in ("eyewhite_R", "iris_R", "eyewhite_L", "iris_L", "lashes_R", "lashes_L", "brow_R", "brow_L", "lip_lower", "lip_upper"):
    t5[n] = np.zeros_like(L[n])
t5["hair"] = shift(L["hair"], dy=-6)
tests[5] = (tests[5][0], compose(t5))
x0, y0, x1, y1 = 230, 20, 860, 880
row = [label(u8(img[y0:y1, x0:x1]), title) for title, img in tests]
save_png(PREVIEW / "motion_test.png", np.vstack([np.hstack(row[:3]), np.hstack(row[3:])]))

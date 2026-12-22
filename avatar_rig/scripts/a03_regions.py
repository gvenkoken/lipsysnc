"""ADIM 3 – Katman bölgeleri: baş / gövde / saç / kaş / göz açıklığı / iris / dudaklar.
Her bölge için ikili "çekirdek" maske üretir (work/regions.npz) ve isabeti görmek için önizleme çizer.
"""
from scipy.interpolate import splprep, splev
from common import *

img = read_source().astype(np.float32)
H, W = img.shape[:2]
lm = np.load(WORK / "landmarks.npy")[:, :2]
A = np.load(WORK / "person_alpha.npy")
seg = {n: load_png(WORK / f"seg_{n}.png").astype(np.float32) / 244 for n in ("hair", "face_skin", "body_skin", "clothes")}
guide = img / 255


def spline_mask(points, closed=True, n=400):
    """Noktalardan geçen yumuşak kapalı eğrinin içini doldurur (alt piksel hassasiyetiyle)."""
    pts = np.asarray(points, np.float64)
    tck, _ = splprep([np.r_[pts[:, 0], pts[0, 0]], np.r_[pts[:, 1], pts[0, 1]]], s=0, per=closed)
    xs, ys = splev(np.linspace(0, 1, n, endpoint=False), tck)
    m = np.zeros((H, W), np.uint8)
    cv2.fillPoly(m, [np.round(np.stack([xs, ys], -1) * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    return m > 127


def dil(m, r):
    return cv2.dilate(m.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))) > 0


def ero(m, r):
    return cv2.erode(m.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))) > 0


def largest(m):
    n, lab, stats, _ = cv2.connectedComponentsWithStats(m.astype(np.uint8), connectivity=8)
    return lab == (1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])) if n > 1 else m


def fill_holes(m):
    inv = np.pad((~m).astype(np.uint8), 1, constant_values=1)
    _, lab = cv2.connectedComponents(inv, connectivity=4)
    return ~((lab == lab[0, 0])[1:-1, 1:-1])


R = {}
lum = cv2.cvtColor(img.astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float32)

# --- Baş (saç + yüz + kulak) / gövde: bölge haritası görüntü kenarlarına oturtulur (çene çizgisi) ---
head_p = cv2.ximgproc.guidedFilter(guide, np.clip(seg["hair"] + seg["face_skin"], 0, 1), 10, 2e-4)
body_p = cv2.ximgproc.guidedFilter(guide, np.clip(seg["body_skin"] + seg["clothes"], 0, 1), 10, 2e-4)
head = fill_holes(largest((head_p > body_p) & (A > 0.5)))
head = cv2.medianBlur(head.astype(np.uint8) * 255, 9) > 127
R["head"] = head

# --- Saç: baş içinde, ten ile sınırı (saç çizgisi) görüntüye oturtulur ---
hair_p = cv2.ximgproc.guidedFilter(guide, seg["hair"], 6, 1e-4)
skin_p = cv2.ximgproc.guidedFilter(guide, seg["face_skin"], 6, 1e-4)
hair = (hair_p > skin_p) & (hair_p > 0.3)
f_lum = cv2.cvtColor(load_png(WORK / "person_rgb.png"), cv2.COLOR_BGR2GRAY)
hair |= (A > 0.02) & ~dil(skin_p > 0.5, 2) & dil(hair, 45) & ~dil(body_p > 0.5, 3) & (f_lum < 125)      # uçuşan teller de saça dahil
hair = cv2.medianBlur(hair.astype(np.uint8) * 255, 5) > 127
R["hair"] = hair

# --- Dudaklar ---
lips = spline_mask(lm[LIPS_OUTER])
R["lips"] = lips
# Dudak arası çizgi: iç dudak noktaları çevresindeki en koyu çizgi
xl, xr = lm[61, 0], lm[291, 0]
upper_in = lm[[78, 191, 80, 81, 82, 13, 312, 311, 310, 415, 308]]
lower_in = lm[[78, 95, 88, 178, 87, 14, 317, 402, 318, 324, 308]]
xs = np.arange(W, dtype=np.float32)
y_guess = (np.interp(xs, upper_in[:, 0], upper_in[:, 1]) + np.interp(xs, lower_in[:, 0], lower_in[:, 1])) / 2
sm = cv2.GaussianBlur(lum, (0, 0), 1.2)
y_line = y_guess.copy()
for x in range(int(xl) + 2, int(xr) - 1):
    ys = np.arange(int(y_guess[x]) - 6, int(y_guess[x]) + 7)
    col = sm[ys, x]
    k = int(np.argmin(col))
    if 0 < k < len(ys) - 1:                                     # parabolle alt piksel
        d = col[k - 1] - 2 * col[k] + col[k + 1]
        y_line[x] = ys[k] + (0.5 * (col[k - 1] - col[k + 1]) / d if d > 1e-6 else 0)
    else:
        y_line[x] = ys[k]
core = slice(int(xl) + 2, int(xr) - 1)
y_s = y_line.copy()
y_s[core] = cv2.GaussianBlur(cv2.medianBlur(y_line[core].reshape(1, -1).astype(np.float32), 5), (0, 0), 3).ravel()
# Köşelerin dışına, köşedeki eğimi koruyarak uzat
for side, x0, step in (("l", int(xl) + 6, -1), ("r", int(xr) - 6, 1)):
    slope = np.clip((y_s[x0] - y_s[x0 - 8 * step]) / 8, -0.5, 0.5)
    x = x0 + step
    while 0 <= x < W:
        y_s[x] = y_s[x0] + slope * abs(x - x0) * np.exp(-abs(x - x0) / 40)
        x += step
R["mouth_line"] = y_s

# --- Göz açıklıkları ve irisler (iris çemberi, görünen limbus kenarına oturtulur) ---
def bilinear(a, x, y):
    return cv2.remap(a, x.astype(np.float32).reshape(1, -1), y.astype(np.float32).reshape(1, -1), cv2.INTER_LINEAR).ravel()

lum_s = cv2.GaussianBlur(lum, (0, 0), 0.8)
ang = np.linspace(0, 2 * np.pi, 180, endpoint=False)
for side, ring, iris in (("R", EYE_R, IRIS_R), ("L", EYE_L, IRIS_L)):
    R[f"eye_{side}"] = opening = spline_mask(lm[ring])
    inside = ero(opening, 2).astype(np.float32)
    c0 = lm[iris[0]]; r0 = np.linalg.norm(lm[iris[1:]] - c0, axis=1).mean()
    best = (-1e9, c0[0], c0[1], r0)
    for cx in np.arange(c0[0] - 6, c0[0] + 6.01, 0.5):
        for cy in np.arange(c0[1] - 5, c0[1] + 5.01, 0.5):
            for r in np.arange(r0 - 4, r0 + 2.01, 0.25):
                px, py = cx + r * np.cos(ang), cy + r * np.sin(ang)
                vis_ = bilinear(inside, px, py) > 0.5                      # yalnızca göz açıklığında görünen yay
                if vis_.sum() < 40:
                    continue
                g = bilinear(lum_s, cx + (r + 1.5) * np.cos(ang), cy + (r + 1.5) * np.sin(ang)) - \
                    bilinear(lum_s, cx + (r - 1.5) * np.cos(ang), cy + (r - 1.5) * np.sin(ang))
                score = g[vis_].mean()
                if score > best[0]:
                    best = (score, cx, cy, r)
    R[f"iris_{side}"] = np.array(best[1:])
    print(f"iris {side}: nokta ({c0[0]:.1f}, {c0[1]:.1f}, r={r0:.2f}) -> görüntü ({best[1]:.1f}, {best[2]:.1f}, r={best[3]:.2f}), kenar kontrastı {best[0]:.1f}")

# --- Kaşlar: geniş gölgeleri değil yalnızca ince koyu kılları yakalayan "black-hat" dönüşümü ---
blackhat = cv2.morphologyEx(cv2.GaussianBlur(lum, (0, 0), 1.0), cv2.MORPH_BLACKHAT,
                            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 41)))
for side, idx in (("R", BROW_R), ("L", BROW_L)):
    poly = np.zeros((H, W), np.uint8)
    cv2.fillPoly(poly, [np.round(lm[idx]).astype(np.int32)], 1)
    zone = dil(poly > 0, 24) & ~dil(R[f"eye_{side}"], 16) & ~dil(hair, 4)
    dark = (blackhat > 14) & zone
    n, lab = cv2.connectedComponents((dark | (poly > 0)).astype(np.uint8), connectivity=8)
    keep = np.isin(lab, np.unique(lab[poly > 0]))
    brow = cv2.morphologyEx(keep.astype(np.uint8), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))) > 0
    R[f"brow_{side}"] = fill_holes(brow)

np.savez_compressed(WORK / "regions.npz", **R)

# --- Önizleme ---
vis = img.copy()
def outline(m, col):
    cnt, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    cv2.drawContours(vis, cnt, -1, col, 1, cv2.LINE_AA)
outline(head, (0, 160, 255)); outline(hair, (255, 0, 0)); outline(lips, (0, 0, 255))
for s in "RL":
    outline(R[f"eye_{s}"], (0, 255, 0)); outline(R[f"brow_{s}"], (255, 0, 255))
    x, y, r = R[f"iris_{s}"]
    cv2.circle(vis, (int(round(x * 16)), int(round(y * 16))), int(round(r * 16)), (255, 255, 0), 1, cv2.LINE_AA, 4)
for x in range(int(xl) - 20, int(xr) + 21):
    vis[int(round(y_s[x])), x] = (0, 255, 255)
save_png(PREVIEW / "a03_regions.png", vis.astype(np.uint8))
e = lm[EYE_R + EYE_L]
ex0, ey0, ex1, ey1 = int(e[:, 0].min()) - 50, int(e[:, 1].min()) - 80, int(e[:, 0].max()) + 50, int(e[:, 1].max()) + 40
save_png(PREVIEW / "a03_regions_eyes.png", cv2.resize(vis[ey0:ey1, ex0:ex1].astype(np.uint8), None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC))
m = lm[LIPS_OUTER]
save_png(PREVIEW / "a03_regions_mouth.png", cv2.resize(vis[int(m[:, 1].min()) - 40:int(m[:, 1].max()) + 40, int(m[:, 0].min()) - 50:int(m[:, 0].max()) + 50].astype(np.uint8), None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC))
for k in ("head", "hair", "lips", "eye_R", "eye_L", "brow_R", "brow_L"):
    ys, xs_ = np.nonzero(R[k]); print(k, "kutu", xs_.min(), ys.min(), xs_.max(), ys.max(), "alan", R[k].sum())

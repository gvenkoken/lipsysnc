"""ADIM 6 – Katmanlardan uygulama rig'i: 12 ağız karesi + 7 göz karesi (web/public/mouth-rig, web/public/eye-rig).

Uygulamanın beklediği düzen korunur: 1122×1117 tuval, siyah zemin, her anda tek ağız ve tek göz katmanı;
katmanlar ortak, kenarı yumuşak bir maskeyle kırpılır ve maske dışında referansla birebir aynıdır.

Ağız : alt dudak ve çene aşağı, üst dudak hafif yukarı kaydırılır; açılan araya ağız içi ve dişler çizilir.
Göz  : kırpma için üst kapak (kirpik bandıyla) iner, kapak yüzeyi ten dolgusundan gelir; bakış için iris kaydırılır.
"""
import hashlib
from common import *

CAN_W, CAN_H, OX, OY = 1122, 1117, 18, 0             # uygulama tuvali ve portrenin tuvaldeki konumu
WEB = PROJECT / "web" / "public"
man = load_json(LAYERS / "manifest.json")
W, H = man["canvas"]["width"], man["canvas"]["height"]
L = {e["name"]: load_png(LAYERS / e["file"]).astype(np.float32) for e in man["layers"] if e["name"] != "background"}
CLIP = {e["name"]: e["clip"] for e in man["layers"] if "clip" in e}
ORDER = [e["name"] for e in man["layers"] if e["name"] != "background"]
R = dict(np.load(WORK / "regions.npz"))
lm = np.load(WORK / "landmarks.npy")[:, :2]
yy, xx = np.mgrid[:H, :W].astype(np.float32)
u8 = lambda a: np.clip(np.round(a), 0, 255).astype(np.uint8)


def translate(layer, dx, dy):
    m = np.float32([[1, 0, dx], [0, 1, dy]])
    pre = np.dstack([layer[..., :3] * layer[..., 3:] / 255, layer[..., 3]])
    out = cv2.warpAffine(pre, m, (W, H), flags=cv2.INTER_CUBIC, borderValue=0)
    a = np.clip(out[..., 3], 0, 255)
    return np.dstack([np.clip(out[..., :3] / np.maximum(a, 1e-3)[..., None] * 255, 0, 255), a])


def compose(layers=L, hide=()):
    """Katmanları siyah zemin üzerine birleştirir (kaynak koordinatlarında)."""
    comp = np.zeros((H, W, 3), np.float32)
    for n in ORDER:
        if n in hide:
            continue
        a = layers[n][..., 3] / 255
        if n in CLIP:
            a = a * layers[CLIP[n]][..., 3] / 255
        comp = over(layers[n][..., :3], a, comp)
    return comp


REF = np.round(compose())                                              # nötr kare (8 bit değerler)
PLATE = compose(hide=("eyewhite_R", "iris_R", "eyewhite_L", "iris_L", "lashes_R", "lashes_L"))   # gözler yerine ten

# ====================================================================================================
# AĞIZ
# ====================================================================================================
line = R["mouth_line"].astype(np.float64)
mcx = (lm[61, 0] + lm[291, 0]) / 2
mhw = (lm[291, 0] - lm[61, 0]) / 2 + 2
chin_y = lm[152, 1]
M_CX, M_CY, M_RX, M_RY_UP, M_RY_DN = mcx, line[int(mcx)] + 57, 180.0, 112.0, 185.0
m_rho = np.hypot((xx - M_CX) / M_RX, (yy - M_CY) / np.where(yy < M_CY, M_RY_UP, M_RY_DN))
mouth_alpha = 1 - smoothstep(m_rho, 0.88, 1.0)
mouth_win = 1 - smoothstep(m_rho, 0.45, 0.85)                           # kaydırma maske kenarından önce sıfırlanır
MOUTH_BOX = [int(M_CX - M_RX) - 1, int(M_CY - M_RY_UP) - 1, int(M_CX + M_RX) + 2, int(M_CY + M_RY_DN) + 2]
G_MAX = 24.0                                                           # en açık karede dudak aralığı (px)
POS = {1: 0, 6: 1 / 3, 7: 2 / 3, 2: 1, 8: 1.5, 3: 2, 9: 2 + 1 / 3, 10: 2 + 2 / 3, 4: 3, 11: 3 + 1 / 3, 12: 3 + 2 / 3, 5: 4}
crease = cv2.GaussianBlur(REF, (0, 0), 1.0)[np.round(line[int(mcx) - 30:int(mcx) + 30]).astype(int), np.arange(int(mcx) - 30, int(mcx) + 30)]
CAVITY = np.median(crease, 0) * 0.32                                   # ağız içi: dudak arası çizginin koyu tonu
TOOTH = np.array([178.0, 190.0, 198.0])                                # BGR, gölgede kirli beyaz
TONGUE = np.array([74.0, 66.0, 132.0])
TOOTH_EDGES = (0, 27, -27, 48, -48, 66, -66)


def mouth_frame(gap):
    if gap <= 0.01:
        return REF.copy()
    dl, ul, jaw = 0.86 * gap, 0.14 * gap, 0.38 * gap
    x0, y0, x1, y1 = MOUTH_BOX
    map_y = yy.copy()
    y_up = np.full(W, np.nan); y_lo = np.full(W, np.nan)
    ys = np.arange(H, dtype=np.float64)
    for x in range(x0, x1):
        ln = line[x]
        t = (x - mcx) / mhw
        shape = max(0.0, 1 - abs(t) ** 2.4) ** 0.9 if abs(t) < 1 else 0.0
        win = mouth_win[:, x].astype(np.float64)
        rel = ys - ln
        w_lip = 0.5 * (1 + np.cos(np.pi * np.clip(rel / 75, 0, 1)))
        w_jaw = smoothstep(rel, 0, 45) * (1 - smoothstep(ys, chin_y + 15, chin_y + 105))
        d_low = (dl * shape * w_lip + jaw * np.exp(-0.5 * ((x - mcx) / 125) ** 2) * w_jaw) * win
        d_up = -ul * shape * 0.5 * (1 + np.cos(np.pi * np.clip(-rel / 24, 0, 1))) * win
        w_ln = np.interp(ln, ys, win)
        yu, yl = ln - ul * shape * w_ln, ln + dl * shape * w_ln
        up_src = np.r_[ys[ys < ln], ln]; up_out = np.r_[(ys + d_up)[ys < ln], yu]
        lo_src = np.r_[ln, ys[ys > ln]]; lo_out = np.r_[yl, (ys + d_low)[ys > ln]]
        col = np.where(ys <= yu, np.interp(ys, up_out, up_src), np.where(ys >= yl, np.interp(ys, lo_out, lo_src), ln))
        map_y[:, x] = col
        y_up[x], y_lo[x] = yu, yl
    warped = cv2.remap(REF, xx, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    warped = np.clip(warped, 0, 255)

    # --- ağız içi ---
    g = (y_lo - y_up)[None, :]
    yu, yl = y_up[None, :], y_lo[None, :]
    with np.errstate(invalid="ignore", divide="ignore"):
        v = np.clip((yy - yu) / np.maximum(g, 1e-3), 0, 1)
        t = (xx - mcx) / mhw
        inside = np.nan_to_num(smoothstep(yy - yu, -0.7, 0.9) * smoothstep(yl - yy, -0.7, 0.9) * smoothstep(g, 0.4, 1.8))
        edge_d = np.minimum(yy - yu, yl - yy)
        interior = CAVITY[None, None, :] * (0.55 + 0.75 * (1 - np.sin(np.pi * v)) ** 2)[..., None]
        interior = interior * (0.55 + 0.45 * smoothstep(np.nan_to_num(edge_d), 0, 3.5))[..., None]
        # dil
        a_tongue = smoothstep(v, 0.42, 0.85) * np.clip(1 - (t / 0.62) ** 2, 0, 1) * smoothstep(g, 8, 15) * 0.85
        interior = over(np.broadcast_to(TONGUE, interior.shape) * (0.42 + 0.34 * v)[..., None], np.nan_to_num(a_tongue), interior)
        # alt dişler
        tl = np.clip(0.24 * g - 2.4, 0, 4.5) * np.clip(1 - np.abs(t / 0.55) ** 3, 0, 1)
        a_low = np.nan_to_num(smoothstep(yy - (yl - tl), -0.5, 1.0) * (tl > 0.4))
        sep = np.ones_like(xx)
        for b in TOOTH_EDGES:
            sep *= 1 - 0.17 * np.exp(-((xx - mcx - b) / 1.0) ** 2)
        side = 0.6 + 0.4 * np.cos(np.pi / 2 * np.clip(t / 0.85, -1, 1))
        interior = over(np.broadcast_to(TOOTH, interior.shape) * (0.6 * side * sep)[..., None], a_low, interior)
        # üst dişler: üst dudağın gölgesinde, yanlara doğru kararır
        th = np.clip(0.52 * g - 1.2, 0, 9.5) * np.clip(1 - np.abs(t / 0.8) ** 3, 0, 1)
        a_up = np.nan_to_num(smoothstep((yu + th) - yy, -0.5, 1.0) * (th > 0.4))
        shade = side * sep * (0.7 + 0.3 * smoothstep(np.nan_to_num(yy - yu), 0, 4.5))
        interior = over(np.broadcast_to(TOOTH, interior.shape) * shade[..., None], a_up, interior)
    interior = cv2.GaussianBlur(np.nan_to_num(interior), (0, 0), 0.7)
    out = over(interior, inside, warped)
    # maske dışı ve kenar bandı birebir referans
    return np.where((mouth_alpha < 1)[..., None] & (mouth_win <= 0)[..., None], REF, out)


# ====================================================================================================
# GÖZ
# ====================================================================================================
EYES = {}
for s in "RL":
    O = R[f"eye_{s}"]
    cols = np.flatnonzero(O.any(0))
    top = np.full(W, np.nan); bot = np.full(W, np.nan)
    top[cols] = np.argmax(O[:, cols], 0)
    bot[cols] = H - 1 - np.argmax(O[::-1, cols], 0)
    k = cv2.getGaussianKernel(9, 2.0).ravel()
    for arr in (top, bot):
        seg_ = np.pad(arr[cols], 4, mode="edge")
        arr[cols] = np.convolve(seg_, k, mode="valid")
    EYES[s] = dict(cols=cols, top=top, bot=bot, cx=float(cols.mean()), cy=float(np.nanmean((top + bot) / 2)))
E_RX, E_RY = 60.0, 33.0
e_rho = np.minimum(*[np.hypot((xx - EYES[s]["cx"]) / E_RX, (yy - EYES[s]["cy"]) / E_RY) for s in "RL"])
eye_alpha = 1 - smoothstep(e_rho, 0.88, 1.0)
EYE_BOX = [int(min(EYES[s]["cx"] for s in "RL") - E_RX) - 1, int(min(EYES[s]["cy"] for s in "RL") - E_RY) - 1,
           int(max(EYES[s]["cx"] for s in "RL") + E_RX) + 2, int(max(EYES[s]["cy"] for s in "RL") + E_RY) + 2]
BAND = 9.0                                                             # üst kirpik çizgisini içine alan bant (px)
for s in "RL":
    e = EYES[s]
    e["top2"] = np.nan_to_num(e["top"]).astype(np.float32); e["bot2"] = np.nan_to_num(e["bot"]).astype(np.float32)
    # göz bölgesinin tamamı (kirpik + kapak kenarı + açıklık), kenarı yumuşak
    e["area"] = np.maximum(L[f"lashes_{s}"][..., 3], L[f"eyewhite_{s}"][..., 3]) / 255


REF_SOFT = cv2.GaussianBlur(REF, (0, 0), 1.3)
STRIP = 6.0                                                            # kirpik bandının üstündeki, kapağa uzatılan ten şeridi (px)


def eyes_closed(c):
    """c: 0 açık … 1 kapalı. Üst kapak, kirpik bandıyla birlikte iner.
    Kapak yüzeyi, bandın hemen üstündeki tenin aşağı doğru uzatılmasıyla oluşur (üstte çevreyle kesintisiz),
    kirpiğe doğru ten dolgusunun aydınlık tonuna yaklaşır."""
    out = REF.copy()
    for s in "RL":
        e = EYES[s]
        top = e["top2"][None, :]
        shift = (c * np.maximum(0, e["bot2"] - e["top2"] - 0.5))[None, :]
        edge = top + shift
        wcol = smoothstep(shift, 0, 3)
        y_a = top - BAND - STRIP
        tv = np.clip((yy - y_a) / np.maximum(edge - BAND - y_a, 1), 0, 1)
        stretch = cv2.remap(REF_SOFT, xx, (y_a + (yy - y_a) * STRIP / (STRIP + shift)).astype(np.float32), cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_REPLICATE)
        m = (0.7 * smoothstep(tv, 0.12, 0.85))[..., None]
        lid = stretch * (1 - m) + PLATE * 0.95 * m
        lid = lid * (1 - 0.08 * smoothstep(yy, edge - BAND - 5, edge - BAND + 1))[..., None]       # kirpik dibinde hafif gölge
        a_lid = wcol * smoothstep(yy, y_a, y_a + 1.5) * (1 - smoothstep(yy, edge - 1.0, edge + 1.0))
        out = over(lid, a_lid, out)
        band = cv2.remap(REF, xx, yy - shift, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        a_band = smoothstep(yy, edge - BAND - 1.5, edge - BAND + 2.5) * (1 - smoothstep(yy, edge + 0.8, edge + 2.0)) * wcol
        out = over(np.clip(band, 0, 255), a_band, out)
        sh = smoothstep(yy, edge + 0.8, edge + 2.0) * (1 - smoothstep(yy, edge + 2.0, edge + 6.0)) * (yy < e["bot2"][None, :]) * wcol
        out = out * (1 - 0.18 * sh[..., None])
    return out


def eyes_gaze(dx, dy):
    layers = dict(L)
    for s in "RL":
        layers[f"iris_{s}"] = translate(L[f"iris_{s}"], dx, dy)
    return compose(layers)


eye_win = (1 - smoothstep(e_rho, 0.70, 0.86))[..., None]               # değişiklik maske kenarından önce sıfırlanır
inside_mask = lambda frame: REF + (frame - REF) * eye_win
EYE_FRAMES = [("Düz bakış", lambda: REF.copy()), ("Hafif kapanma", lambda: inside_mask(eyes_closed(0.34))),
              ("Yarım kapalı", lambda: inside_mask(eyes_closed(0.68))), ("Kapalı", lambda: inside_mask(eyes_closed(1.0))),
              ("Sağa bakış", lambda: inside_mask(eyes_gaze(6.5, 0.3))), ("Sola bakış", lambda: inside_mask(eyes_gaze(-6.5, 0.3))),
              ("Yukarı bakış", lambda: inside_mask(eyes_gaze(0, -3.6)))]

# ====================================================================================================
# Tuvale yerleştirme, kırpma, yazma
# ====================================================================================================
def to_canvas(img, fill=0.0):
    c = np.full((CAN_H, CAN_W) + img.shape[2:], fill, np.float32)
    h = min(CAN_H - OY, H)
    c[OY:OY + h, OX:OX + W] = img[:h]
    return c


def box_to_canvas(b):
    x0, y0, x1, y1 = b
    return x0 + OX, y0 + OY, x1 + OX, y1 + OY


ref_c = u8(to_canvas(REF))
m_alpha_c = u8(to_canvas(mouth_alpha) * 255)
e_alpha_c = u8(to_canvas(eye_alpha) * 255)
assert not (m_alpha_c.astype(bool) & e_alpha_c.astype(bool)).any(), "ağız ve göz maskeleri kesişiyor"


def write_rig(folder, prefix, box, alpha_c, frames):
    """frames: [(id, tam tuval kare)] -> kırpılmış katmanlar + rapor."""
    x0, y0, x1, y1 = box_to_canvas(box)
    a = alpha_c[y0:y1, x0:x1]
    assert alpha_c.sum() == a.sum(), "maske kırpma kutusuna sığmıyor"
    digest = hashlib.sha256(a.tobytes()).hexdigest()
    report = []
    for fid, frame in frames:
        f8 = u8(to_canvas(frame))
        diff = (f8 != ref_c).any(-1)
        outside = int((diff & (alpha_c == 0)).sum())
        assert outside == 0, f"{prefix}-{fid:02d}: maske dışında {outside} piksel değişti"
        fname = f"{prefix}-{fid:02d}.png"
        save_png(folder / fname, np.dstack([f8[y0:y1, x0:x1], a]))
        report.append(dict(id=fid, file=fname, width=x1 - x0, height=y1 - y0, alphaHash=digest, changed=int(diff.sum())))
    mask = np.dstack([np.full(a.shape + (3,), 255, np.uint8), a])
    return dict(x=x0, y=y0, width=x1 - x0, height=y1 - y0), mask, report


mouth_dir, eye_dir = WEB / "mouth-rig", WEB / "eye-rig"
for d in (mouth_dir, eye_dir):
    for old in d.glob("*.png"):
        old.unlink()

mouth_frames = [(fid, mouth_frame(G_MAX * (POS[fid] / 4) ** 1.12)) for fid in range(1, 13)]
eye_frames = [(i + 1, fn()) for i, (_, fn) in enumerate(EYE_FRAMES)]

m_crop, m_mask, m_rep = write_rig(mouth_dir, "mouth", MOUTH_BOX, m_alpha_c, mouth_frames)
e_crop, e_mask, e_rep = write_rig(eye_dir, "eyes", EYE_BOX, e_alpha_c, eye_frames)

# Taban: tam opak maskenin altı boşaltılır (yarı saydam kenarın altında el değmemiş ten kalır)
base = np.dstack([ref_c, np.full((CAN_H, CAN_W), 255, np.uint8)])
mouth_base = base.copy(); mouth_base[m_alpha_c == 255, 3] = 0
both_base = mouth_base.copy(); both_base[e_alpha_c == 255, 3] = 0
save_png(mouth_dir / "reference.png", base)
save_png(mouth_dir / "base.png", mouth_base)
save_png(mouth_dir / "mouth-mask.png", m_mask)
save_png(eye_dir / "base.png", both_base)
save_png(eye_dir / "eye-mask.png", e_mask)

save_json(dict(version=3, canvas=dict(width=CAN_W, height=CAN_H), crop=m_crop, base="base.png", reference="reference.png",
               mask="mouth-mask.png", mainFrames=[1, 2, 3, 4, 5], openingOrder=[1, 6, 7, 2, 8, 3, 9, 10, 4, 11, 12, 5],
               source="inputs/portrait.png (avatar_rig/scripts/a06_rig.py)",
               frames=[dict(id=r["id"], file=r["file"], width=r["width"], height=r["height"], sourceOutsideCropChangedPixels=0,
                            outsideCropChangedPixels=0, outsideMaskChangedPixels=0, insideCropChangedPixels=r["changed"],
                            alphaHash=r["alphaHash"]) for r in m_rep]), mouth_dir / "manifest.json")
save_json(dict(version=2, canvas=dict(width=CAN_W, height=CAN_H), crop=e_crop, base="base.png", mask="eye-mask.png",
               source="inputs/portrait.png (avatar_rig/scripts/a06_rig.py)",
               frames=[dict(id=r["id"], file=r["file"], width=r["width"], height=r["height"], alphaHash=r["alphaHash"],
                            outsideMaskChangedPixels=0, insideChangedPixels=r["changed"]) for r in e_rep],
               timing=dict(blinkMinMs=7000, blinkMaxMs=11000, gazeMinMs=16000, gazeMaxMs=24000)), eye_dir / "manifest.json")
print("ağız kırpma:", m_crop, "| göz kırpma:", e_crop)
print("ağız karelerinde değişen piksel:", [r["changed"] for r in m_rep])
print("göz karelerinde değişen piksel:", [r["changed"] for r in e_rep])

# ====================================================================================================
# Önizleme: uygulamanın çizdiği gibi (taban + ağız katmanı + göz katmanı)
# ====================================================================================================
def render(mouth_id, eye_id):
    out = both_base[..., :3].astype(np.float32) * (both_base[..., 3:] / 255)
    for d, pre, crop, fid in ((mouth_dir, "mouth", m_crop, mouth_id), (eye_dir, "eyes", e_crop, eye_id)):
        lay = load_png(d / f"{pre}-{fid:02d}.png").astype(np.float32)
        x, y, w, h = crop["x"], crop["y"], crop["width"], crop["height"]
        out[y:y + h, x:x + w] = over(lay[..., :3], lay[..., 3] / 255, out[y:y + h, x:x + w])
    return u8(out)


worst = 0
for mid in range(1, 13):
    for eid in range(1, 8):
        r_ = render(mid, eid)
        worst = max(worst, int(((r_ != ref_c).any(-1) & (m_alpha_c == 0) & (e_alpha_c == 0)).sum()))
print("84 birleşimde maskeler dışında değişen piksel (en fazla):", worst)


def tag(img, text):
    bar = np.full((24, img.shape[1], 3), 30, np.uint8)
    cv2.putText(bar, text, (5, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (235, 235, 235), 1, cv2.LINE_AA)
    return np.vstack([bar, img])


mx0, my0 = int(mcx) + OX - 150, int(line[int(mcx)]) + OY - 60
order = [1, 6, 7, 2, 8, 3, 9, 10, 4, 11, 12, 5]
tiles = [tag(render(i, 1)[my0:my0 + 230, mx0:mx0 + 300], f"agiz {i:02d}  p={POS[i]:.2f}") for i in order]
save_png(PREVIEW / "rig_mouths.png", np.vstack([np.hstack(tiles[i:i + 4]) for i in (0, 4, 8)]))
ex0, ey0 = e_crop["x"] - 20, e_crop["y"] - 40
names = ["duz", "hafif kapali", "yarim kapali", "kapali", "saga", "sola", "yukari"]
tiles = [tag(cv2.resize(render(1, i)[ey0:ey0 + 150, ex0:ex0 + e_crop["width"] + 40], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
             f"goz {i:02d} {names[i - 1]}") for i in range(1, 8)]
tiles.append(np.zeros_like(tiles[0]))
save_png(PREVIEW / "rig_eyes.png", np.vstack([np.hstack(tiles[i:i + 2]) for i in (0, 2, 4, 6)]))
faces = [tag(render(m, e)[30:900, 190:930], t) for m, e, t in ((1, 1, "notr"), (3, 1, "agiz 03"), (5, 1, "agiz 05 (en acik)"), (4, 4, "agiz 04 + goz kapali"))]
save_png(PREVIEW / "rig_faces.png", np.hstack(faces))
save_png(PREVIEW / "rig_reference.png", ref_c)

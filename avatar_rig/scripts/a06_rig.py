"""ADIM 6 – Katmanlardan uygulama rig'i (web/public/mouth-rig, web/public/eye-rig).

Tuval 1122×1117, zemin siyah. Baş ve gövde ayrı katmandır; uygulama başı boyun ekseninde hafifçe oynatır:
  body  : gövde + boyun (opak, siyah zemin üzerinde)
  head  : baş (ten, yüz, saç) – ağız ve göz maskelerinin altı boşaltılmış, saydam zeminli
  mouth : 12 açıklık × 3 şekil (nötr, yuvarlak o/u, yayvan e/i) ağız katmanı
  eyes  : 7 göz katmanı
Ağız ve göz katmanları ortak, kenarı yumuşak maskeyle kırpılır; maske dışında başla birebir aynıdır.
Uygulama başı şöyle kurar: head + ağız katmanı + göz katmanı ("lighter" toplamı), sonra gövdenin üstüne çizer.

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


def group_alpha(names):
    keep = np.ones((H, W), np.float32)
    for n in names:
        a = L[n][..., 3] / 255
        keep *= 1 - (a * L[CLIP[n]][..., 3] / 255 if n in CLIP else a)
    return 1 - keep


HEAD = [n for n in ORDER if n != "body"]
FULL = np.round(compose())                                             # baş + gövde, nötr kare (yalnızca önizleme/denetim)
BODY = np.round(compose(hide=HEAD))                                    # gövde, siyah zemin üzerinde
# Baş grubu siyah üzerine birleştirilir: renkler alfa ile çarpılmış (premultiplied) olur
REF = np.round(compose(hide=("body",)))                                # nötr baş (8 bit değerler)
HEAD_A = group_alpha(HEAD)
# --- Baş hareketi için ek yeri ---
# 1) Baş, çene altında boyna doğru yumuşak bir bantla uzatılır (renk aynı olduğundan durağan kare değişmez);
#    baş eğildiğinde çene kenarı keskin bir çizgi yerine boyunla kaynaşır.
# 2) Gövdenin başın arkasında kalan boyun dolgusu kenarlardan içeri çekilir; baş yana kaydığında
#    yanağın arkasından ten rengi bir şerit görünmez, siyah zemin görünür.
_body_a = L["body"][..., 3] / 255
_head_in = (HEAD_A > 0.5).astype(np.uint8)
_d_out = cv2.distanceTransform(1 - _head_in, cv2.DIST_L2, 5)
_d_in = cv2.distanceTransform(_head_in, cv2.DIST_L2, 5)
_b, _g, _r = FULL[..., 0], FULL[..., 1], FULL[..., 2]
_skin = cv2.GaussianBlur(((_r > 110) & (_r > _g + 12) & (_g > _b)).astype(np.float32), (0, 0), 2.0)
_ext = (1 - smoothstep(_d_out, 2, 16)) * _body_a * smoothstep(_skin, 0.6, 0.95) * (yy > man["anchors"]["chin"][1] - 110)
_ext = _ext * (1 - HEAD_A)
REF = np.round(REF + FULL * _ext[..., None])
HEAD_A = HEAD_A + _ext
_er = cv2.GaussianBlur(cv2.erode(_body_a.astype(np.float32), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (49, 49))), (0, 0), 5.0)
# Boynun çeneyle birleştiği noktanın çevresinde dolgu tam kalır (boyun çizgisi kopmasın), yukarı doğru içeri çekilir
_touch = (cv2.dilate(_head_in, np.ones((5, 5), np.uint8)) > 0) & (_head_in == 0) & (_body_a > 0.9) & (_skin > 0.9)
_cx = man["anchors"]["chin"][0]
_rise = np.zeros((H, W), np.float32)
for _side in (xx < _cx, xx >= _cx):
    _yj = yy[_touch & _side].min()
    _rise = np.where(_side, smoothstep(_yj - yy, 8, 40), _rise)
_bf = 1 - smoothstep(_d_in, 0, 4) * _rise * (1 - np.minimum(1, _er))
_bf = _bf * smoothstep(xx, 0, 36) * smoothstep(W - 1 - xx, 0, 36)       # omuzlar tuval kenarında yumuşakça biter (zemin artık siyah değil)
BODY = BODY * _bf[..., None]                                           # alfa ile çarpılmış renk
BODY_A = _body_a * _bf
# Başın arkasında kalan dolgunun kenarı yumuşatılır: baş kayınca pürüzlü bir kenar değil, yumuşak bir geçiş görünür
_hid = smoothstep(_d_in, 0, 3)
BODY = np.round(BODY + (cv2.GaussianBlur(BODY, (0, 0), 3.0) - BODY) * _hid[..., None])
BODY_A = BODY_A + (cv2.GaussianBlur(BODY_A, (0, 0), 3.0) - BODY_A) * _hid
PLATE = compose(hide=("body", "eyewhite_R", "iris_R", "eyewhite_L", "iris_L", "lashes_R", "lashes_L"))   # gözler yerine ten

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
G_MAX = 36.0                                                           # en açık karede dudak aralığı (px)
POS = {1: 0, 6: 1 / 3, 7: 2 / 3, 2: 1, 8: 1.5, 3: 2, 9: 2 + 1 / 3, 10: 2 + 2 / 3, 4: 3, 11: 3 + 1 / 3, 12: 3 + 2 / 3, 5: 4}
crease = cv2.GaussianBlur(REF, (0, 0), 1.0)[np.round(line[int(mcx) - 30:int(mcx) + 30]).astype(int), np.arange(int(mcx) - 30, int(mcx) + 30)]
CAVITY = np.median(crease, 0) * 0.32                                   # ağız içi: dudak arası çizginin koyu tonu
# Ağız içi ve dişler (BGR). Dişler kafatasına bağlıdır: üst dişlerin kesici kenarı sabit durur, dudaklar açıldıkça görünür.
DEEP = np.array([15.0, 15.0, 42.0])                                    # boğaza doğru koyu, sıcak bordo (mora kaçmaz)
MOUTH_RED = np.array([36.0, 34.0, 98.0])                               # ağız tabanı / yanak içi
TONGUE = np.array([80.0, 76.0, 156.0])
TOOTH = np.array([188.0, 218.0, 240.0])                                # doğal fildişi; ağız içinde gölgede kalır, parlak beyaz değildir
TOOTH_WARMTH = np.array([1.13, 1.10, 1.0])                             # gölge koyulaştıkça ton sıcağa kayar (gri-mavi bant oluşmaz)
UPPER_TEETH = ((0, 27, 1.00), (27, 48, 0.90), (48, 66, 0.97), (66, 82, 0.80), (82, 96, 0.72))   # (iç kenar, dış kenar, boy): kesici, yan kesici, köpek, azılar
LOWER_TEETH = ((0, 16, 1.00), (16, 32, 1.00), (32, 47, 1.05), (47, 62, 0.90), (62, 76, 0.80))
UPPER_EDGE = 6.5                                                       # üst kesicilerin, kapalı dudak çizgisinin altına sarkması (px)


def tooth_row(dist, teeth):
    """Dişlerin enine profili. Döner: (boy, kabarıklık, diş arası koyuluğu); boy diş kenarlarında kısalır (yuvarlak köşe)."""
    length = np.zeros_like(dist); bulge = np.ones_like(dist); gap = np.ones_like(dist)
    for a, b, size in teeth:
        m = (dist >= a) & (dist < b)
        u = np.clip((dist - a) / (b - a), 0, 1) * 2 - 1
        length = np.where(m, size * (1 - 0.24 * np.abs(u) ** 3.2), length)
        bulge = np.where(m, 0.84 + 0.16 * (1 - u * u), bulge)
        if a > 0:
            gap *= 1 - 0.22 * np.exp(-((dist - a) / 1.1) ** 2)
    return length, bulge, gap


SHAPES = {"neutral": (0, 0.0, 1.0), "round": (100, 0.21, 1.12), "wide": (200, -0.055, 0.9)}   # ad: (kimlik ofseti, yatay daralma, aralık çarpanı)
# Şekil penceresi dudakların tamamında (köşeler dahil) tamdır; maske kenarından önce ve çeneye inmeden sıfırlanır.
# Böylece yuvarlak karede ağız köşeleri gerçekten içe (~%15), yayvan karede dışa (~%5) gider.
shape_win = (1 - smoothstep(m_rho, 0.70, 0.87)) * (1 - smoothstep(yy - line[np.clip(xx.astype(int), 0, W - 1)], 38.0, 95.0))


def reshape(img, k):
    """Ağzı yatayda daraltır (k>0: yuvarlak) ya da genişletir (k<0: yayvan); etki maske kenarından önce biter."""
    if k == 0:
        return img
    return cv2.remap(img, (M_CX + (xx - M_CX) * (1 + k * shape_win)).astype(np.float32), yy, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


SMILE_OFFSET, SMILE_LIFT, SMILE_K = 300, 4.5, -0.03                   # gülümseme: ağız köşeleri yukarı (px) ve hafifçe dışa


def mouth_frame(gap, k=0.0, lift=0.0):
    """Baş karesi döner: (alfa ile çarpılmış renk, alfa). lift>0: köşeler yukarı kalkar (gülümseme)."""
    rgb, alpha = mouth_open(gap)
    if lift:
        corner = np.exp(-0.5 * ((np.abs(xx - mcx) - mhw) / 34) ** 2) * np.exp(-0.5 * ((yy - line[np.clip(xx.astype(int), 0, W - 1)]) / 30) ** 2)
        map_y = (yy + lift * corner * shape_win).astype(np.float32)     # köşede pencere tam: kalkış gerçekten görünür
        rgb = cv2.remap(rgb, xx, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        alpha = cv2.remap(alpha, xx, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    rgb, alpha = np.clip(reshape(rgb, k), 0, 255), np.clip(reshape(alpha, k), 0, 1)
    keep = (mouth_alpha < 1) & (mouth_win <= 0) & (shape_win <= 0)     # maske dışı ve kenar bandı birebir referans
    return np.where(keep[..., None], REF, rgb), np.where(keep, HEAD_A, alpha)


def mouth_open(gap):
    if gap <= 0.01:
        return REF.copy(), HEAD_A.copy()
    dl, ul, jaw = 0.76 * gap, 0.24 * gap, 0.6 * gap
    x0, y0, x1, y1 = MOUTH_BOX
    map_y = yy.copy()
    y_up = np.full(W, np.nan); y_lo = np.full(W, np.nan)
    ys = np.arange(H, dtype=np.float64)
    for x in range(x0, x1):
        ln = line[x]
        t = (x - mcx) / mhw
        shape = max(0.0, 1 - abs(t) ** 2.4) ** 0.9 if abs(t) < 1 else 0.0
        low = max(0.0, 1 - abs(t) ** 3.2) ** 0.75 if abs(t) < 1 else 0.0   # alt dudak daha düz bir yay çizer (U biçimi)
        win = mouth_win[:, x].astype(np.float64)
        rel = ys - ln
        w_lip = 0.5 * (1 + np.cos(np.pi * np.clip(rel / 75, 0, 1)))
        w_jaw = smoothstep(rel, 0, 45) * (1 - smoothstep(ys, chin_y + 15, chin_y + 105))
        d_low = (dl * low * w_lip + jaw * np.exp(-0.5 * ((x - mcx) / 125) ** 2) * w_jaw) * win
        d_up = -ul * shape * 0.5 * (1 + np.cos(np.pi * np.clip(-rel / 24, 0, 1))) * win
        w_ln = np.interp(ln, ys, win)
        yu, yl = ln - ul * shape * w_ln, ln + dl * low * w_ln
        up_src = np.r_[ys[ys < ln], ln]; up_out = np.r_[(ys + d_up)[ys < ln], yu]
        lo_src = np.r_[ln, ys[ys > ln]]; lo_out = np.r_[yl, (ys + d_low)[ys > ln]]
        col = np.where(ys <= yu, np.interp(ys, up_out, up_src), np.where(ys >= yl, np.interp(ys, lo_out, lo_src), ln))
        map_y[:, x] = col
        y_up[x], y_lo[x] = yu, yl
    warped = cv2.remap(REF, xx, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    warped = np.clip(warped, 0, 255)
    alpha = np.clip(cv2.remap(HEAD_A, xx, map_y, cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE), 0, 1)   # çene kenarı da iner

    # --- ağız içi ---
    g = (y_lo - y_up)[None, :]
    yu, yl = y_up[None, :], y_lo[None, :]
    with np.errstate(invalid="ignore", divide="ignore"):
        v = np.clip((yy - yu) / np.maximum(g, 1e-3), 0, 1)
        t = (xx - mcx) / mhw
        inside = np.nan_to_num(smoothstep(yy - yu, -0.7, 0.9) * smoothstep(yl - yy, -0.7, 0.9) * smoothstep(g, 0.4, 1.8))
        edge_d = np.minimum(yy - yu, yl - yy)
        centre = np.clip(1 - np.abs(t) ** 3, 0, 1)                      # ağız köşelerine doğru kararma
        # zemin: yukarıda (dişlerin arkası, boğaz) koyu, aşağıda ağız tabanının kırmızısı; çok dar aralıkta dudak arası gölgesi
        floor = DEEP[None, None, :] + (MOUTH_RED - DEEP)[None, None, :] * (smoothstep(v, 0.35, 1.0) * (0.45 + 0.55 * centre))[..., None]
        interior = CAVITY[None, None, :] * 1.15 + (floor - CAVITY[None, None, :] * 1.15) * smoothstep(g, 2.0, 9.0)[..., None]
        interior = interior * (0.6 + 0.4 * smoothstep(np.nan_to_num(edge_d), 0, 3.5))[..., None]
        # dil: ağız tabanında, alt dişlerin arkasında yumuşak bir kabarıklık (dışarı taşmaz)
        a_tongue = smoothstep(v, 0.5, 0.92) * np.clip(1 - (t / 0.68) ** 2, 0, 1) * smoothstep(g, 11, 22) * 0.75
        interior = over(np.broadcast_to(TONGUE, interior.shape) * (0.46 + 0.3 * v)[..., None], np.nan_to_num(a_tongue), interior)
        dist = np.abs(xx - mcx)
        side = (0.2 + 0.8 * np.cos(np.pi / 2 * np.clip(t / 0.98, -1, 1))) ** 1.7
        # alt dişler: çeneyle birlikte iner, yalnızca geniş açılışta alt dudağın üstünde görünür
        l_len, l_bulge, l_gap = tooth_row(dist, LOWER_TEETH)
        tl = np.clip(0.24 * g - 3.0, 0, 7.5) * l_len * np.clip(1 - np.abs(t / 0.62) ** 3, 0, 1)
        a_low = np.nan_to_num(smoothstep(yy - (yl - tl), -0.6, 0.9) * (tl > 0.5)) * 0.85
        low_tone = 0.5 * side * l_bulge * l_gap * (0.82 + 0.18 * smoothstep(np.nan_to_num(yy - (yl - tl)), 0, 3))
        interior = over(TOOTH * low_tone[..., None] ** TOOTH_WARMTH, a_low, interior)
        # üst dişler: kesici kenar sabittir (dudak çizgisinin biraz altı), köşelere doğru yükselir ve kaybolur
        u_len, u_bulge, u_gap = tooth_row(dist, UPPER_TEETH)
        arc = np.clip(1 - np.abs(t / 1.02) ** 2.6, 0, 1)
        y_edge = line[None, :].astype(np.float32) + UPPER_EDGE * u_len * arc - 2.5 * (1 - arc)
        a_up = np.nan_to_num(smoothstep(y_edge - yy, -0.6, 0.8) * (dist < UPPER_TEETH[-1][1]) * (arc > 0.05))
        a_up = a_up * (0.25 + 0.67 * np.nan_to_num(smoothstep(g, 3.0, 14.0)))            # dar aralıkta dişler seçilmez, ağız açıldıkça belirir
        lip_shadow = 0.46 + 0.36 * smoothstep(np.nan_to_num(yy - yu), 0.0, 8.0)             # üst dudağın dişlere düşen gölgesi
        tip = 1 - 0.07 * smoothstep(yy, y_edge - 2.5, y_edge)                                # kesici kenarda hafif saydamlık
        up_tone = side * u_bulge * u_gap * lip_shadow * tip
        interior = over(TOOTH * up_tone[..., None] ** TOOTH_WARMTH, a_up, interior)
    interior = cv2.GaussianBlur(np.nan_to_num(interior), (0, 0), 0.7)
    return over(interior, inside, warped), np.maximum(alpha, inside)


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
    """Bakış: iris, göz açıklığının içinde görüntünün kendisi kaydırılarak oynatılır (çevresindeki göz akı esner).
    Göz akı gerçek piksellerden geldiği için bakışta renk değiştirmez; kapaklar ve kirpikler yerinde kalır."""
    out = REF.copy()
    for s in "RL":
        a = man["anchors"][f"iris_{s}"]
        w = 1 - smoothstep(np.hypot(xx - a["x"], yy - a["y"]), a["r"] + 2, a["r"] + 24)
        moved = cv2.remap(REF, (xx - dx * w).astype(np.float32), (yy - dy * w).astype(np.float32), cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
        opening = cv2.GaussianBlur(cv2.erode((R[f"eye_{s}"] > 0).astype(np.float32), np.ones((3, 3), np.uint8)), (0, 0), 1.2)
        out = out + (np.clip(moved, 0, 255) - out) * opening[..., None]
    return out


eye_win = (1 - smoothstep(e_rho, 0.70, 0.86))[..., None]               # değişiklik maske kenarından önce sıfırlanır
inside_mask = lambda frame: REF + (frame - REF) * eye_win
EYE_FRAMES = [("Düz bakış", lambda: REF.copy()), ("Hafif kapanma", lambda: inside_mask(eyes_closed(0.34))),
              ("Yarım kapalı", lambda: inside_mask(eyes_closed(0.68))), ("Kapalı", lambda: inside_mask(eyes_closed(1.0))),
              ("Sağa bakış", lambda: inside_mask(eyes_gaze(6.5, 0.3))), ("Sola bakış", lambda: inside_mask(eyes_gaze(-6.5, 0.3))),
              ("Yukarı bakış", lambda: inside_mask(eyes_gaze(0, -3.6))),
              ("Hafif sağa", lambda: inside_mask(eyes_gaze(2.6, 0.1))), ("Hafif sola", lambda: inside_mask(eyes_gaze(-2.6, 0.1))),
              ("Hafif aşağı", lambda: inside_mask(eyes_gaze(0, 1.7)))]

# ====================================================================================================
# KAŞ: kaş katmanları yukarı kaydırılır, altından ten dolgusu görünür. Maske göz maskesine değmez.
# ====================================================================================================
_brow = np.maximum(L["brow_R"][..., 3], L["brow_L"][..., 3]) / 255
_brow_zone = cv2.GaussianBlur(cv2.dilate((_brow > 0.05).astype(np.float32), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 41))), (0, 0), 6.0)
_clear = smoothstep(e_rho, 1.0, 1.22)                                  # göz maskesinin dışı
brow_alpha = smoothstep(_brow_zone, 0.25, 0.75) * _clear
brow_alpha[brow_alpha < 1 / 255] = 0
brow_win = (smoothstep(_brow_zone, 0.55, 0.95) * smoothstep(e_rho, 1.08, 1.3))[..., None]
_ys, _xs = np.nonzero(brow_alpha > 0)
BROW_BOX = [int(_xs.min()) - 1, int(_ys.min()) - 1, int(_xs.max()) + 2, int(_ys.max()) + 2]
BROW_RAISE = 4.5


def brows_raised(d):
    layers = dict(L)
    for s in "RL":
        layers[f"brow_{s}"] = translate(L[f"brow_{s}"], 0, -d)
    return REF + (compose(layers, hide=("body",)) - REF) * brow_win


print("kaşın göz maskesi çevresinde kalan (kaydırılamayan) payı: %.1f%%" % (100 * (_brow * (1 - smoothstep(e_rho, 1.08, 1.3))).sum() / _brow.sum()))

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


def save_webp(path, img, quality=101):                                  # 101: kayıpsız
    ok, buf = cv2.imencode(".webp", img, [cv2.IMWRITE_WEBP_QUALITY, quality])
    assert ok
    buf.tofile(str(path))


def straight(pre, alpha):
    """Alfa ile çarpılmış renk + alfa (0…1) -> 8 bit düz renkli RGBA."""
    a = np.clip(alpha, 0, 1)
    rgb = np.where(a[..., None] > 1e-4, pre / np.maximum(a, 1e-4)[..., None], 0)
    return np.dstack([u8(rgb), u8(a * 255)])


ref_c, head_a_c = to_canvas(REF), to_canvas(HEAD_A)
m_alpha_c, e_alpha_c = to_canvas(mouth_alpha), to_canvas(eye_alpha)
assert not ((m_alpha_c > 0) & (e_alpha_c > 0)).any(), "ağız ve göz maskeleri kesişiyor"


def write_rig(folder, prefix, box, mask_c, frames, quality=101):
    """frames: [(id, renk, alfa)] kaynak koordinatlarında -> maskeyle kırpılmış katmanlar + rapor."""
    x0, y0, x1, y1 = box_to_canvas(box)
    m = mask_c[y0:y1, x0:x1]
    assert (mask_c > 0).sum() == (m > 0).sum(), "maske kırpma kutusuna sığmıyor"
    report = []
    for fid, rgb, alpha in frames:
        rgb_c, a_c = to_canvas(rgb), to_canvas(alpha)
        diff = (np.abs(rgb_c - ref_c).max(-1) > 0.5) | (np.abs(a_c - head_a_c) > 0.002)
        outside = int((diff & (mask_c == 0)).sum())
        assert outside == 0, f"{prefix}-{fid:02d}: maske dışında {outside} piksel değişti"
        fname = f"{prefix}-{fid:02d}.webp"
        save_webp(folder / fname, straight(rgb_c[y0:y1, x0:x1] * m[..., None], a_c[y0:y1, x0:x1] * m), quality)
        report.append(dict(id=fid, file=fname, width=x1 - x0, height=y1 - y0, changed=int(diff.sum())))
    return dict(x=x0, y=y0, width=x1 - x0, height=y1 - y0), report


mouth_dir, eye_dir = WEB / "mouth-rig", WEB / "eye-rig"
for d in (mouth_dir, eye_dir):
    for old in list(d.glob("*.png")) + list(d.glob("*.webp")):
        old.unlink()

OPENING = [1, 6, 7, 2, 8, 3, 9, 10, 4, 11, 12, 5]
mouth_frames, shape_of = [], {}
for name, (offset, k, gain) in SHAPES.items():
    for fid in OPENING:
        if offset and fid == 1:
            continue                                                    # kapalı ağzın tek şekli var
        mouth_frames.append((fid + offset, *mouth_frame(gain * G_MAX * (POS[fid] / 4) ** 1.12, k)))
        shape_of[fid + offset] = name
for fid in OPENING:                                                     # gülümseyen ağız: kapalıdan en açığa
    mouth_frames.append((fid + SMILE_OFFSET, *mouth_frame(1.04 * G_MAX * (POS[fid] / 4) ** 1.12, SMILE_K, SMILE_LIFT))); shape_of[fid + SMILE_OFFSET] = "smile"
eye_frames = [(i + 1, fn(), HEAD_A) for i, (_, fn) in enumerate(EYE_FRAMES)]
brow_frames = [(1, REF.copy(), HEAD_A), (2, brows_raised(BROW_RAISE), HEAD_A)]
b_alpha_c = to_canvas(brow_alpha)
assert not ((b_alpha_c > 0) & ((e_alpha_c > 0) | (m_alpha_c > 0))).any(), "kaş maskesi göz/ağız maskesiyle kesişiyor"

m_crop, m_rep = write_rig(mouth_dir, "mouth", MOUTH_BOX, m_alpha_c, mouth_frames)
e_crop, e_rep = write_rig(eye_dir, "eyes", EYE_BOX, e_alpha_c, eye_frames)
b_crop, b_rep = write_rig(eye_dir, "brows", BROW_BOX, b_alpha_c, brow_frames)

# Baş tabanı: maskelerin altı maske oranında boşaltılır; katman "lighter" ile eklenince toplam tam olarak kareyi verir
keep_c = (1 - m_alpha_c) * (1 - e_alpha_c) * (1 - b_alpha_c)
save_webp(mouth_dir / "head.webp", straight(ref_c * keep_c[..., None], head_a_c * keep_c))
save_webp(mouth_dir / "body.webp", straight(to_canvas(BODY), to_canvas(BODY_A)))
save_png(mouth_dir / "reference.png", np.dstack([u8(to_canvas(FULL)), np.full((CAN_H, CAN_W), 255, np.uint8)]))
pivot = [round(man["anchors"]["head_pivot"][0] + OX, 2), round(man["anchors"]["head_pivot"][1] + OY, 2)]

save_json(dict(version=5, canvas=dict(width=CAN_W, height=CAN_H), crop=m_crop, body="body.webp", head="head.webp", reference="reference.png",
               pivot=dict(x=pivot[0], y=pivot[1]), mainFrames=[1, 2, 3, 4, 5], openingOrder=OPENING,
               shapes={n: v[0] for n, v in SHAPES.items()},
               source="inputs/portrait.png (avatar_rig/scripts/a06_rig.py)",
               frames=[dict(id=r["id"], shape=shape_of[r["id"]], file=r["file"], width=r["width"], height=r["height"],
                            outsideMaskChangedPixels=0, insideChangedPixels=r["changed"]) for r in m_rep]), mouth_dir / "manifest.json")
save_json(dict(version=4, canvas=dict(width=CAN_W, height=CAN_H), crop=e_crop,
               brows=dict(crop=b_crop, frames=[dict(id=r["id"], file=r["file"], width=r["width"], height=r["height"]) for r in b_rep], raisePx=BROW_RAISE),
               source="inputs/portrait.png (avatar_rig/scripts/a06_rig.py)",
               frames=[dict(id=r["id"], file=r["file"], width=r["width"], height=r["height"],
                            outsideMaskChangedPixels=0, insideChangedPixels=r["changed"]) for r in e_rep],
               timing=dict(blinkMinMs=2600, blinkMaxMs=5200, gazeMinMs=3500, gazeMaxMs=8000)), eye_dir / "manifest.json")
print("ağız kırpma:", m_crop, "| göz kırpma:", e_crop, "| baş ekseni:", pivot)
size = lambda d: sum(f.stat().st_size for f in d.iterdir()) / 1e6
print(f"boyut: mouth-rig {size(mouth_dir):.2f} MB ({len(m_rep)} ağız katmanı), eye-rig {size(eye_dir):.2f} MB")

# ====================================================================================================
# Denetim ve önizleme: uygulamanın çizdiği gibi (gövde, üstüne baş = taban + ağız katmanı + göz katmanı)
# ====================================================================================================
def premult(rgba):
    a = rgba[..., 3:].astype(np.float32) / 255
    return np.round(rgba[..., :3].astype(np.float32) * a), a[..., 0]    # tarayıcı tuvali de 8 bit, alfa ile çarpılmış saklar


head_p, head_a = premult(load_png(mouth_dir / "head.webp"))
body_c = premult(load_png(mouth_dir / "body.webp"))[0]                     # siyah zemin üzerinde gövde
EXACT = {fid: (to_canvas(rgb), to_canvas(a)) for fid, rgb, a in mouth_frames}
EXACT_EYE = {fid: to_canvas(rgb) for fid, rgb, a in eye_frames}


def render_head(mouth_id, eye_id, brow_id=1):
    p, a = head_p.copy(), head_a.copy()
    for d, pre, crop, fid in ((mouth_dir, "mouth", m_crop, mouth_id), (eye_dir, "eyes", e_crop, eye_id), (eye_dir, "brows", b_crop, brow_id)):
        lp, la = premult(load_png(d / f"{pre}-{fid:02d}.webp"))
        x, y, w, h = crop["x"], crop["y"], crop["width"], crop["height"]
        p[y:y + h, x:x + w] += lp; a[y:y + h, x:x + w] += la
    return np.clip(p, 0, 255), np.clip(a, 0, 1)


def render(mouth_id, eye_id, brow_id=1):
    p, a = render_head(mouth_id, eye_id, brow_id)
    return u8(p + body_c * (1 - a[..., None]))


err, err95, out_err = 0.0, 0.0, 0.0
outside_c = (m_alpha_c == 0) & (e_alpha_c == 0)
for fid in EXACT:
    for eid in (1, 4, 5):
        want = EXACT[fid][0] + (EXACT_EYE[eid] - ref_c) + to_canvas(BODY) * (1 - EXACT[fid][1][..., None])
        d = np.abs(render(fid, eid).astype(np.float32) - want).max(-1)
        err, err95 = max(err, float(d[~outside_c].max())), max(err95, float(np.percentile(d[~outside_c], 99)))
        out_err = max(out_err, float(d[outside_c].max()))
print(f"uygulama çizimi ile kayıpsız kare farkı ({len(EXACT)}×3 birleşim, 0–255): maskelerde en fazla {err:.0f}, %99'luk {err95:.1f}; maske dışında en fazla {out_err:.0f}")
print("nötr kare ile özgün birleşim farkı (omuz kenarları hariç, en fazla):", int(np.abs(render(1, 1).astype(np.float32) - to_canvas(FULL))[:, 60:-60].max()))


def tag(img, text):
    bar = np.full((24, img.shape[1], 3), 30, np.uint8)
    cv2.putText(bar, text, (5, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (235, 235, 235), 1, cv2.LINE_AA)
    return np.vstack([bar, img])


mx0, my0 = int(mcx) + OX - 150, int(line[int(mcx)]) + OY - 60
tiles = [tag(render(i, 1)[my0:my0 + 230, mx0:mx0 + 300], f"agiz {i:02d}  p={POS[i]:.2f}") for i in OPENING]
save_png(PREVIEW / "rig_mouths.png", np.vstack([np.hstack(tiles[i:i + 4]) for i in (0, 4, 8)]))
rows = []
for name, (offset, k, gain) in SHAPES.items():
    rows.append(np.hstack([tag(render(i + offset, 1)[my0:my0 + 230, mx0:mx0 + 300], f"{name} {i + offset}") for i in (2, 3, 4, 5)]))
rows.append(np.hstack([tag(render(i + SMILE_OFFSET, 1)[my0:my0 + 230, mx0:mx0 + 300], f"smile {i + SMILE_OFFSET}") for i in (2, 3, 4, 5)]))
save_png(PREVIEW / "rig_shapes.png", np.vstack(rows))
ex0, ey0 = e_crop["x"] - 20, e_crop["y"] - 40
names = ["duz", "hafif kapali", "yarim kapali", "kapali", "saga", "sola", "yukari"]
tiles = [tag(cv2.resize(render(1, i)[ey0:ey0 + 150, ex0:ex0 + e_crop["width"] + 40], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
             f"goz {i:02d} {names[i - 1]}") for i in range(1, 8)]
names += ["hafif saga", "hafif sola", "hafif asagi"]
tiles += [tag(cv2.resize(render(1, i)[ey0:ey0 + 150, ex0:ex0 + e_crop["width"] + 40], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
              f"goz {i:02d} {names[i - 1]}") for i in range(8, 11)]
save_png(PREVIEW / "rig_eyes.png", np.vstack([np.hstack(tiles[i:i + 2]) for i in (0, 2, 4, 6, 8)]))
fx0, fy0 = b_crop["x"] - 30, b_crop["y"] - 40
save_png(PREVIEW / "rig_expression.png", np.hstack([tag(render(m, 1, b)[fy0:fy0 + 420, fx0:fx0 + b_crop["width"] + 60], t)
                                                    for m, b, t in ((1, 1, "notr"), (1, 2, "kas kalkik"), (301, 1, "hafif gulumseme"), (301, 2, "gulumseme + kas"))]))
faces = [tag(render(m, e)[30:900, 190:930], t) for m, e, t in ((1, 1, "notr"), (3, 1, "agiz 03"), (5, 1, "agiz 05 (en acik)"), (4, 4, "agiz 04 + goz kapali"))]
save_png(PREVIEW / "rig_faces.png", np.hstack(faces))
save_png(PREVIEW / "rig_reference.png", u8(to_canvas(FULL)))


def posed(mouth_id, eye_id, deg, dx, dy):
    """Uygulamadaki baş hareketi: baş, boyun ekseni çevresinde döner ve kayar."""
    p, a = render_head(mouth_id, eye_id)
    m = cv2.getRotationMatrix2D(tuple(pivot), -deg, 1.0); m[:, 2] += (dx, dy)
    p, a = cv2.warpAffine(p, m, (CAN_W, CAN_H), flags=cv2.INTER_LINEAR), cv2.warpAffine(a, m, (CAN_W, CAN_H), flags=cv2.INTER_LINEAR)
    return u8(p + body_c * (1 - a[..., None]))


poses = [(1, 1, 0, 0, 0, "duz"), (203, 1, 2.4, 6, 3, "saga egik 2.4 + yayvan"), (105, 5, -2.4, -6, -3, "sola egik 2.4 + yuvarlak"), (5, 4, 0, 0, 9, "one egik + goz kapali")]
save_png(PREVIEW / "rig_head_motion.png", np.hstack([tag(posed(m, e, r, x, y)[20:900, 180:940], t) for m, e, r, x, y, t in poses]))

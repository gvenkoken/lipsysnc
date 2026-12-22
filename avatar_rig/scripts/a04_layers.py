"""ADIM 4 – Katmanlar ve altlarındaki temiz dolgular.

Kural: bir alt katman yalnızca üstündeki katmanın TAM OPAK olduğu yerde değiştirilir (dolgu), üst katmanların rengi
kaynağın kendisidir. Böylece katmanlar sırayla üst üste konduğunda kaynak görüntü birebir geri gelir; katman
oynatıldığında ise altından temiz ten / boyun / arka plan çıkar.

Çıktı: layers/*.png (tam tuval, RGBA), layers/manifest.json, preview/a04_*.png
"""
from common import *

img = read_source().astype(np.float32)
H, W = img.shape[:2]
A = np.load(WORK / "person_alpha.npy")
Fp = load_png(WORK / "person_rgb.png").astype(np.float32)          # arka plandan arındırılmış kişi rengi
BG = load_png(WORK / "bg_plate.png").astype(np.float32)
R = dict(np.load(WORK / "regions.npz"))
lm = np.load(WORK / "landmarks.npy")[:, :2]
seg_neck = load_png(WORK / "seg_body_skin.png").astype(np.float32) / 244
S = Fp
yy, xx = np.mgrid[:H, :W].astype(np.float32)


def dil(m, r):
    return cv2.dilate(m.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))) > 0


def ero(m, r):
    return cv2.erode(m.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))) > 0


def dist_out(m):
    return cv2.distanceTransform((~m).astype(np.uint8), cv2.DIST_L2, 5)


def dist_in(m):
    return cv2.distanceTransform(m.astype(np.uint8), cv2.DIST_L2, 5)


def feather_out(m, w):
    """Maske içinde 1; dışarı doğru w pikselde yumuşakça 0."""
    return 1 - smoothstep(dist_out(m), 0, w)


def feather_in(m, w):
    """Maske dışında 0; içeri doğru w pikselde yumuşakça 1."""
    return smoothstep(dist_in(m), 0, w)


def norm_blur(color, valid, sigma):
    w = cv2.GaussianBlur(valid.astype(np.float32), (0, 0), sigma)
    c = cv2.GaussianBlur(color * valid[..., None].astype(np.float32), (0, 0), sigma)
    return c / np.maximum(w, 1e-4)[..., None], w


HP = S - cv2.GaussianBlur(S, (0, 0), 4)                              # ten dokusu (ince ayrıntı)
OFFSETS = sorted(((dx, dy) for dx in range(-240, 241, 12) for dy in range(-240, 241, 12) if (dx or dy)),
                 key=lambda o: o[0] ** 2 + o[1] ** 2)


def texture_for(mask, donor_ok):
    """mask içindeki her piksele, temiz tenden kaydırılarak alınmış doku atar (önce en çok alanı kapatan kaydırma)."""
    out = np.zeros_like(S)
    remaining = mask.copy()
    total = int(mask.sum())
    ys, xs = np.nonzero(mask)
    y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    for _ in range(40):
        if remaining.sum() < max(4, 0.002 * total):
            break
        sub = remaining[y0:y1, x0:x1]
        best = (0, None, None)
        for dx, dy in OFFSETS:
            sy0, sx0 = y0 + dy, x0 + dx
            if sy0 < 0 or sx0 < 0 or sy0 + (y1 - y0) > H or sx0 + (x1 - x0) > W:
                continue
            ok = sub & donor_ok[sy0:sy0 + (y1 - y0), sx0:sx0 + (x1 - x0)]
            n = int(ok.sum())
            if n > best[0] * 1.15:                                    # yakın kaydırmaları yeğle
                best = (n, (dx, dy), ok)
        if best[1] is None:
            break
        dx, dy = best[1]
        ok = best[2]
        out[y0:y1, x0:x1][ok] = HP[y0 + dy:y1 + dy, x0 + dx:x1 + dx][ok]
        sub[ok] = False
    return out


def skin_plate(base, fill, source_ok, donor_ok, blend=3, sigma=4):
    """base içinde `fill` bölgesini çevredeki temiz tenden doldurur: yumuşak renk geçişi + ten dokusu."""
    low, wsum = norm_blur(base, source_ok, sigma)
    low = pull_push(low, ((wsum > 0.25) & ~fill).astype(np.float32))
    low_in = cv2.GaussianBlur(low, (0, 0), 2)
    filled = low_in + texture_for(fill, donor_ok)
    t = (feather_in(fill, blend) if blend > 0 else fill.astype(np.float32))[..., None]
    return base + t * (filled - base)


# ====================================================================================================
# Bölgeler
# ====================================================================================================
head, hair, lips = R["head"], R["hair"], R["lips"]
opaque = A >= 0.999
# Baş, çenenin altındaki 4 piksellik boyun teniyle birlikte alınır: boyun dolgusunda çene kenarı izi kalmaz
head = head | (dil(head, 4) & (seg_neck > 0.3) & opaque)
# Siluetin yarı saydam kenar bandı da en yakın opak pikselin ait olduğu parçaya (baş / gövde) verilir;
# yoksa baş oynatıldığında gövde katmanında eski siluetin ince izi kalır
solid = A > 0.5
_, near_lab = cv2.distanceTransformWithLabels((~solid).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
sy, sx = np.nonzero(solid)
is_head = np.zeros(near_lab.max() + 1, bool)
is_head[near_lab[sy, sx]] = head[sy, sx]
head = np.where(solid, head, is_head[near_lab] & (dist_out(solid) < 40))
M_hair = dil(hair, 7)
M_lips = dil(lips, 7)
M_eye = {s: dil(R[f"eye_{s}"], 10) for s in "RL"}
M_brow = {s: dil(R[f"brow_{s}"], 7) for s in "RL"}
# Maskelerin hemen dışında kalan ince koyu yapılar (kaş ucu kılları, kirpik uçları, kapak kıvrımı) en yakın
# katmana eklenir; böylece ten dolgusunda koyu iz kalmaz
lum = cv2.cvtColor(np.clip(S, 0, 255).astype(np.uint8), cv2.COLOR_BGR2GRAY).astype(np.float32)
blackhat = cv2.morphologyEx(cv2.GaussianBlur(lum, (0, 0), 1.0), cv2.MORPH_BLACKHAT,
                            cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (41, 41)))
for s_ in "RL":
    d_brow, d_eye = dist_out(M_brow[s_]), dist_out(M_eye[s_])
    extra = (blackhat > 9) & (np.minimum(d_brow, d_eye) < 16) & head & ~dil(hair, 6)
    M_brow[s_] = M_brow[s_] | dil(extra & (d_brow <= d_eye), 3)
    M_eye[s_] = M_eye[s_] | dil(extra & (d_eye < d_brow), 3)
    for M, k in ((M_brow, 21), (M_eye, 9)):                           # kopuk kalan uç kıllar ana parçaya bağlanır
        M[s_] = cv2.morphologyEx(M[s_].astype(np.uint8), cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))) > 0
    M_brow[s_] = M_brow[s_] & ~M_eye[s_]
features = M_lips | M_eye["R"] | M_eye["L"] | M_brow["R"] | M_brow["L"]
skin_vis = head & ~hair
clean = skin_vis & opaque & ~dil(hair, 13) & ~dil(features, 3)       # kaynak olarak kullanılabilecek temiz ten
# Doku vericisi: yüz ovalinin içi, kenar/kıvrım içermeyen düz ten (kulak, burun deliği, kıvrımlar hariç)
oval = np.zeros((H, W), np.uint8)
cv2.fillPoly(oval, [np.round(lm[FACE_OVAL]).astype(np.int32)], 1)
energy = cv2.GaussianBlur(np.abs(HP).max(-1), (0, 0), 3)
donor = ero(clean & (oval > 0), 6) & (energy < 7.5)
donor = ero(dil(ero(donor, 2), 2), 1)
print("doku vericisi piksel:", int(donor.sum()))

# ====================================================================================================
# 1) Ten dolgusu: saç altı (kel), kaş, göz ve dudak yerinde ten
# ====================================================================================================
skin = skin_plate(S, (M_hair | features) & head, clean, donor)

# ====================================================================================================
# 2) Gövde dolgusu: boyun, çenenin altından yukarı doğru uzatılır
# ====================================================================================================
bottom = np.where(head.any(0), H - 1 - np.argmax(head[::-1], axis=0), -1).astype(np.float32)   # sütun başına başın alt satırı
left_touch = head & dil(A < 0.5, 2)
ysl, xsl = np.nonzero(left_touch & (xx < lm[152, 0]) & (yy > lm[1, 1]))
ysr, xsr = np.nonzero(left_touch & (xx > lm[152, 0]) & (yy > lm[1, 1]))
kl, kr = np.argmax(ysl), np.argmax(ysr)
neck_x0, neck_x1 = float(xsl[kl]) + 2, float(xsr[kr]) - 2
depth = bottom[None, :] - yy                                           # başın alt kenarından yukarı doğru derinlik
column = smoothstep(xx, neck_x0 - 1, neck_x0 + 2) * (1 - smoothstep(xx, neck_x1 - 2, neck_x1 + 1))
N = np.where(head, column * (1 - smoothstep(depth, 70, 95)), 0).astype(np.float32)
neck_src = (seg_neck > 0.6) & ~dil(head, 5) & opaque
body_rgb = skin_plate(S, head & (N > 0), neck_src, ero(neck_src, 3), blend=0, sigma=5)
body_rgb = np.where(head[..., None], body_rgb, S)
print(f"boyun kolonu x: {neck_x0:.0f}..{neck_x1:.0f}, başın altında uzatma: 70-95 px")

# ====================================================================================================
# 3) Göz: göz akı (iris silinmiş), iris (tam daire), kirpik/kapak kenarı halkası
# ====================================================================================================
eye = {}
for s in "RL":
    O = R[f"eye_{s}"]
    cx, cy, r = R[f"iris_{s}"]
    rho = np.hypot(xx - cx, yy - cy)
    a_white = feather_out(O, 1.5)
    a_iris = 1 - smoothstep(rho, r - 1.0, r + 4.5)                 # limbusun yumuşak koyu kenarı irisle birlikte taşınır
    # Göz akı: iris bölgesi çevredeki aktan doldurulur
    sclera_src = ero(O, 1) & (rho > r + 5.5)
    white = pull_push(np.where(sclera_src[..., None], S, 0), sclera_src.astype(np.float32))
    white = np.where(sclera_src[..., None], S, cv2.GaussianBlur(white, (0, 0), 1.5))
    white = np.where((O & (rho > r + 5.0))[..., None], S, white)     # akın iristen uzak kısmı kaynakla aynı
    # İris: görünen kısım kaynağa birebir dönecek şekilde çözülür; kapak altındaki kısım simetriyle tamamlanır
    solved = np.clip((S - (1 - a_iris[..., None]) * white) / np.maximum(a_iris, 0.12)[..., None], 0, 255)
    visible = ero(O, 1) & (rho <= r + 4.5)
    _, lab = cv2.distanceTransformWithLabels((~visible).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    vy, vx = np.nonzero(visible)
    lut = np.zeros((lab.max() + 1, 3), np.float32)
    lut[lab[vy, vx]] = cv2.GaussianBlur(solved, (0, 0), 1.0)[vy, vx]
    nearest = cv2.GaussianBlur(lut[lab], (0, 0), 1.5)
    bins = np.clip(np.round(rho * 2).astype(int), 0, int(2 * (r + 4)))
    lower = visible & (yy > cy)                                      # kapak gölgesi almayan alt yarının halka ortalaması
    prof = np.stack([np.bincount(bins[lower], solved[..., c][lower], minlength=bins.max() + 1) for c in range(3)], -1)
    prof /= np.maximum(np.bincount(bins[lower], minlength=bins.max() + 1), 1)[:, None]
    far = smoothstep(dist_out(visible), 2, 9)[..., None]
    hidden = nearest * (1 - far) + prof[bins] * far
    iris_rgb = np.where(O[..., None], solved, hidden)              # görünen kısım birebir, kapak altı tamamlanmış
    a_lash = feather_out(M_eye[s], 6) * (1 - smoothstep(dist_in(O), 0, 2))
    # Onarım: göz akı + iris, kapak kenarındaki koyu pikselleri veremiyorsa orayı kirpik katmanı (kaynak renk) örter
    under = over(np.clip(iris_rgb, 0, 255), a_iris * a_white, over(np.clip(white, 0, 255), a_white, skin))
    miss = np.abs(under - S).max(-1)
    a_lash = np.maximum(a_lash, smoothstep(miss, 1.0, 4.0) * (M_eye[s] & (dist_in(O) < 3)))
    eye[s] = dict(a_white=a_white, white=white, a_iris=a_iris, iris=iris_rgb, a_lash=a_lash)

# ====================================================================================================
# 4) Dudaklar, kaşlar, saç, baş teni: bölge alfaları
# ====================================================================================================
v = yy - R["mouth_line"][None, :].astype(np.float32)
r_lips = feather_out(M_lips, 6)
a_lip_lower = r_lips * smoothstep(v, -3.0, -2.0)
a_lip_upper = r_lips * (1 - smoothstep(v, -0.6, 0.6))
a_brow = {s: feather_out(M_brow[s], 6) for s in "RL"}
a_hair = feather_out(M_hair, 8)
under_hair = head & dil(skin_vis, 50) & ero(opaque, 10)
a_skin = np.maximum(feather_out(skin_vis, 3), feather_in(under_hair | skin_vis, 6) * head)
a_body = np.where(head, N, 1.0).astype(np.float32)

# ====================================================================================================
# 5) Yığın (alttan üste). Siluet kenarında toplam örtü kişi alfasına eşit olacak şekilde paylaştırılır.
# ====================================================================================================
stack = [("body", body_rgb, a_body, "Gövde: ceket, gömlek, boyun (boyun çenenin altına doğru uzatılmış)"),
         ("head_skin", skin, a_skin, "Baş teni: yüz ve kulaklar; saç altı, kaş, göz ve dudak yeri tenle dolu"),
         ("eyewhite_R", eye["R"]["white"], eye["R"]["a_white"], "Göz akı (görüntüde soldaki göz), iris silinmiş"),
         ("iris_R", eye["R"]["iris"], eye["R"]["a_iris"], "İris + göz bebeği, tam daire; göz akının alfasıyla kırpılır"),
         ("eyewhite_L", eye["L"]["white"], eye["L"]["a_white"], "Göz akı (görüntüde sağdaki göz), iris silinmiş"),
         ("iris_L", eye["L"]["iris"], eye["L"]["a_iris"], "İris + göz bebeği, tam daire; göz akının alfasıyla kırpılır"),
         ("lashes_R", S, eye["R"]["a_lash"], "Kirpikler ve göz kapağı kenarı (ortası açık halka)"),
         ("lashes_L", S, eye["L"]["a_lash"], "Kirpikler ve göz kapağı kenarı (ortası açık halka)"),
         ("brow_R", S, a_brow["R"], "Kaş (görüntüde soldaki)"),
         ("brow_L", S, a_brow["L"], "Kaş (görüntüde sağdaki)"),
         ("lip_lower", S, a_lip_lower, "Alt dudak (üst dudağın altına 2-3 px girer)"),
         ("lip_upper", S, a_lip_upper, "Üst dudak"),
         ("hair", S, a_hair, "Saç (tel düzeyinde saydamlık)")]
clip = {"iris_R": "eyewhite_R", "iris_L": "eyewhite_L"}
region = {n: a.astype(np.float32) for n, _, a, _ in stack}

final_alpha = {}
U = np.zeros((H, W), np.float32)
for name, _, r_, _ in reversed(stack):
    eff = region[name] * (region[clip[name]] if name in clip else 1)
    share = np.where(opaque, 1.0, np.clip((A - U) / np.maximum(1 - U, 1e-6), 0, 1))
    a = eff * share if name not in clip else eff                       # kırpılan katman, sahibinin payını kullanır
    final_alpha[name] = a
    if name not in clip:
        U = 1 - (1 - U) * (1 - a)

# Gövde katmanında siluet bandından kalan birkaç piksellik kopuk kırıntılar temizlenir
n_, lab_, stats_, _ = cv2.connectedComponentsWithStats((final_alpha["body"] > 0).astype(np.uint8), connectivity=8)
small = np.isin(lab_, 1 + np.flatnonzero(stats_[1:, cv2.CC_STAT_AREA] < 60))
final_alpha["body"] = np.where(small, 0, final_alpha["body"])
print("gövdeden temizlenen kırıntı piksel:", int(small.sum()))


def quant(rgb, a):
    return np.round(np.clip(rgb, 0, 255)).astype(np.uint8), np.round(np.clip(a, 0, 1) * 255).astype(np.uint8)


def support_bleed(rgb8, a8, r=6):
    """Saydam piksellerin rengini kenardan taşır (ölçeklemede koyu saçak olmasın), uzak pikselleri sıfırlar."""
    keep = dil(a8 > 0, r)
    return np.where(keep[..., None], rgb8, 0)


LAYERS.mkdir(exist_ok=True)
for old in LAYERS.glob("*.png"):
    old.unlink()
manifest_layers = []
bg8 = np.round(BG).astype(np.uint8)
save_png(LAYERS / "00_background.png", np.dstack([bg8, np.full((H, W), 255, np.uint8)]))
manifest_layers.append(dict(index=0, name="background", file="00_background.png", bbox=[0, 0, W, H],
                            note="Temiz arka plan (kişi silinmiş)"))
comp = bg8.astype(np.float32)
written = {}
for i, (name, rgb, _, note) in enumerate(stack, 1):
    # Dosyadaki alfa: kırpılan katmanlarda kırpılmamış (tam) alfa saklanır
    file_alpha = region[name] * np.where(opaque, 1.0, 1.0) if name in clip else final_alpha[name]
    rgb8, a8 = quant(rgb, file_alpha)
    rgb8 = support_bleed(rgb8, a8)
    fname = f"{i:02d}_{name}.png"
    save_png(LAYERS / fname, np.dstack([rgb8, a8]))
    written[name] = (rgb8, a8)
    ys, xs = np.nonzero(a8)
    entry = dict(index=i, name=name, file=fname, bbox=[int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1], note=note)
    if name in clip:
        entry["clip"] = clip[name]
    manifest_layers.append(entry)
    eff8 = a8.astype(np.float32) / 255 * (written[clip[name]][1].astype(np.float32) / 255 if name in clip else 1)
    comp = over(rgb8.astype(np.float32), eff8, comp)

err = np.abs(np.round(comp) - img)
ok1 = (err.max(-1) <= 1).mean() * 100
print(f"katmanlar üst üste: ort hata {err.mean():.4f}, en büyük {err.max():.0f}, %{ok1:.3f} piksel ±1 içinde, "
      f">4 olan piksel {(err.max(-1) > 4).sum()}")
ys, xs = np.nonzero(err.max(-1) > 4)
if len(ys):
    import collections
    print("  >4 hata kümeleri (y,x /50):", collections.Counter(zip((ys // 50 * 50).tolist(), (xs // 50 * 50).tolist())).most_common(6))

anchors = dict(
    iris_R=dict(zip("xyr", map(float, R["iris_R"].round(2)))), iris_L=dict(zip("xyr", map(float, R["iris_L"].round(2)))),
    mouth_corner_R=lm[61].round(2).tolist(), mouth_corner_L=lm[291].round(2).tolist(),
    mouth_line=[[int(x), round(float(R["mouth_line"][x]), 2)] for x in range(int(lm[61, 0]) - 20, int(lm[291, 0]) + 21, 4)],
    chin=lm[152].round(2).tolist(), nose_tip=lm[1].round(2).tolist(), neck_column=[neck_x0, neck_x1],
    head_pivot=[round(float((neck_x0 + neck_x1) / 2), 2), round(float(lm[152, 1]) + 10, 2)])
save_json(dict(version=1, source="inputs/portrait.png", canvas=dict(width=W, height=H),
               order="alttan üste; her katman tam tuval boyutunda, düz (çarpılmamış) alfa",
               layers=manifest_layers, anchors=anchors,
               landmarks=dict(model="MediaPipe FaceLandmarker (478 nokta)", points=lm.round(2).tolist()),
               recomposition=dict(mean_abs_error=round(float(err.mean()), 4), max_abs_error=int(err.max()),
                                  percent_within_1=round(float(ok1), 3))), LAYERS / "manifest.json")
save_png(WORK / "recomposed.png", np.round(comp).astype(np.uint8))
np.savez_compressed(WORK / "plates.npz", skin=np.round(np.clip(skin, 0, 255)).astype(np.uint8),
                    body=np.round(np.clip(body_rgb, 0, 255)).astype(np.uint8))

"""ADIM 2 – Kişi / arka plan ayrımı (saç teli düzeyinde alfa) ve temiz arka plan.
Arka plan pürüzsüz bir geçiş olduğu için önce onu modelliyoruz; alfa, bilinen arka plana göre renk farkından çözülür.
Çıktı: work/bg_plate.png, work/person_alpha.png (16 bit), work/person_rgb.png (arka plan renginden arındırılmış)
"""
from common import *

img = read_source().astype(np.float32)
H, W = img.shape[:2]
seg_bg = load_png(WORK / "seg_background.png").astype(np.float32) / 248
person = 1 - np.clip(seg_bg, 0, 1)

# --- 1) Arka plan: emin olunan piksellerden 2. derece eğilim + kalan farkın yumuşak doldurulması ---
sure_bg = cv2.erode((person < 0.15).astype(np.uint8), np.ones((31, 31), np.uint8)) > 0
yy, xx = np.mgrid[:H, :W].astype(np.float32)
u, v = xx / W * 2 - 1, yy / H * 2 - 1
basis = np.stack([np.ones_like(u), u, v, u * u, u * v, v * v], -1)
idx = np.flatnonzero(sure_bg.ravel())[::7]
coef, *_ = np.linalg.lstsq(basis.reshape(-1, 6)[idx], img.reshape(-1, 3)[idx], rcond=None)
trend = basis @ coef
lo, hi = img[sure_bg].min(0), img[sure_bg].max(0)
resid = pull_push(np.where(sure_bg[..., None], img - trend, 0), sure_bg.astype(np.float32))
resid = cv2.GaussianBlur(resid, (0, 0), 6)
bg = np.clip(trend + resid, lo, hi)
print("arka plan modeli hatası (emin bölgede, ort/max):", np.abs(bg - img)[sure_bg].mean().round(3), np.abs(bg - img)[sure_bg].max().round(2))

# --- 2) Alfa ---
diff = np.abs(cv2.GaussianBlur(img, (0, 0), 0.6) - bg).max(-1)
fg_sure = cv2.erode((person > 0.9).astype(np.uint8), np.ones((11, 11), np.uint8)) > 0
# Ön plan rengi tahmini: her piksel için en yakın emin ön plan pikselinin rengi (kulakta ten, saçta saç, omuzda lacivert)
_, labels = cv2.distanceTransformWithLabels((~fg_sure).astype(np.uint8), cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
ys, xs = np.nonzero(fg_sure)
lut = np.zeros((labels.max() + 1, 3), np.float32)
lut[labels[ys, xs]] = cv2.GaussianBlur(img, (0, 0), 1.5)[ys, xs]
f_near = lut[labels]
f_est = np.where(fg_sure[..., None], img, cv2.GaussianBlur(f_near, (0, 0), 2.5))
d = f_est - bg
den = (d * d).sum(-1)
a_color = np.clip(((img - bg) * d).sum(-1) / np.maximum(den, 1e-3), 0, 1)
a_seg = smoothstep(np.clip(cv2.ximgproc.guidedFilter(img / 255, person, 6, 1e-4), 0, 1), 0.4, 0.6)
conf = smoothstep(np.sqrt(den), 30, 70)                   # ön plan ile arka plan yeterince ayrışıyor mu?
alpha = conf * a_color + (1 - conf) * a_seg
# Kişiden uzak pikseller kesin arka plan; içerisi kesin ön plan
near = cv2.dilate((person > 0.5).astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (81, 81))) > 0
alpha[~near] = 0
alpha[fg_sure] = 1
# Ten ve giysi kenarları serttir: kenarın 2-3 pikseli renkten çözülür, içerisi opak tutulur (saçta tel saydamlığı korunur)
solid = sum(load_png(WORK / f"seg_{n}.png").astype(np.float32) for n in ("face_skin", "body_skin", "clothes")) / 244
solid = cv2.ximgproc.guidedFilter(img / 255, np.clip(solid, 0, 1), 6, 1e-4)
solid = cv2.erode((solid > 0.6).astype(np.uint8), np.ones((5, 5), np.uint8)).astype(np.float32)
alpha = np.maximum(alpha, cv2.GaussianBlur(solid, (0, 0), 1.0) * (solid > 0))
alpha = np.where(alpha < 0.02, 0, np.where(alpha > 0.985, 1, alpha))
# Saçın iç bandında arka plana hiç benzemeyen pikseller (parlamalar) opak kalır
inner = cv2.erode((person > 0.6).astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
alpha = np.where(inner & (diff > 60), np.maximum(alpha, smoothstep(alpha, 0.5, 0.9)), alpha)

# Gövdenin içinde kalan delikler (ör. mendilde hatalı sınıflanan pikseller) kapatılır; saç aralıkları korunur
outside = (alpha < 0.999).astype(np.uint8)
flood = np.pad(outside, 1, constant_values=0)
flood[0, :] = 1; flood[:, 0] = 1; flood[:, -1] = 1          # alt kenar hariç: kişi alttan çerçeveye değiyor
_, lab = cv2.connectedComponents(flood, connectivity=4)
reach = (lab == lab[0, 0])[1:-1, 1:-1]
hair_zone = cv2.dilate((load_png(WORK / "seg_hair.png") > 60).astype(np.uint8), np.ones((41, 41), np.uint8)) > 0
alpha[(outside > 0) & ~reach & ~hair_zone] = 1

# --- 2b) Arka planı inceltme: kişinin hemen dışındaki gerçek piksellerden içeri doğru kesintisiz doldur.
# Böylece kişi oynatıldığında arka planda eski siluetin izi kalmaz.
known = cv2.erode((alpha == 0).astype(np.uint8), np.ones((9, 9), np.uint8)) > 0
fill = pull_push(np.where(known[..., None], img - trend, 0), known.astype(np.float32))
t = smoothstep(cv2.distanceTransform((~known).astype(np.uint8), cv2.DIST_L2, 5), 0, 12)[..., None]
fill = fill * (1 - t) + cv2.GaussianBlur(fill, (0, 0), 5) * t          # içeride yumuşak, kenarda gerçek pikselle sürekli
bg = np.where(known[..., None], img, np.clip(trend + fill, lo, hi))

# --- 3) Arındırılmış ön plan rengi: S = a·F + (1-a)·B  ->  F ---
a3 = alpha[..., None]
f = np.where(a3 > 0.08, (img - (1 - a3) * bg) / np.maximum(a3, 0.08), f_est)
f = np.clip(f, 0, 255)
w = smoothstep(alpha, 0.04, 0.15)[..., None]
f = w * f + (1 - w) * f_est                                # çok saydam piksellerde gürültü yerine komşu rengi
f8 = np.round(f).astype(np.uint8)
bg8 = np.round(bg).astype(np.uint8)        # kişiye 4 pikselden yakın yerler de modelden: silüet izi kalmaz
recon = over(f8.astype(np.float32), alpha, bg8.astype(np.float32))
err = np.abs(recon - img)
print("yeniden birleştirme hatası ort/max/%>2:", err.mean().round(4), err.max().round(2), (100 * (err.max(-1) > 2).mean()).round(4))
print("alfa: saydam %", (alpha == 0).mean().round(3), "opak %", (alpha == 1).mean().round(3), "yarı %", ((alpha > 0) & (alpha < 1)).mean().round(4))

save_png(WORK / "bg_plate.png", bg8)
np.save(WORK / "person_alpha.npy", alpha.astype(np.float32))
save_png(WORK / "person_rgb.png", f8)

# --- Önizleme: zor kenarlar koyu ve canlı zemin üzerinde ---
def show(name, x0, y0, x1, y1, s):
    tiles = []
    for col in ((40, 40, 40), (255, 0, 255), None):
        back = checker(H, W) if col is None else np.full((H, W, 3), col, np.float32)
        tiles.append(over(f8.astype(np.float32), alpha, back)[y0:y1, x0:x1])
    tiles.append(np.repeat(alpha[y0:y1, x0:x1, None] * 255, 3, -1))
    sheet = np.hstack(tiles).astype(np.uint8)
    save_png(PREVIEW / f"a02_{name}.png", cv2.resize(sheet, None, fx=s, fy=s, interpolation=cv2.INTER_CUBIC))
show("hair_left", 250, 30, 500, 330, 2)
show("hair_top", 420, 20, 700, 160, 2)
show("ear_collar", 260, 400, 420, 860, 2)
show("shoulder", 0, 760, 380, 1010, 1)
save_png(PREVIEW / "a02_person_dark.png", over(f8.astype(np.float32), alpha, np.full((H, W, 3), (40, 40, 40), np.float32)).astype(np.uint8))
save_png(PREVIEW / "a02_background.png", bg8)

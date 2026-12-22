"""ADIM 1 – Yüz noktaları (478) ve kaba bölge haritası (saç / yüz / gövde teni / giysi / arka plan).
Çıktı: work/landmarks.npy (piksel), work/seg_*.png (olasılık haritaları, tam çözünürlük), preview/a01_*.png
"""
import cv2
import numpy as np
import mediapipe as mp
from mediapipe.tasks import python as mpt
from mediapipe.tasks.python import vision
from common import *

img = read_source()
H, W = img.shape[:2]
rgb = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)

# --- Yüz noktaları: yüz bölgesini büyüterek daha isabetli nokta al ---
def detect(rgb_img):
    opts = vision.FaceLandmarkerOptions(
        base_options=mpt.BaseOptions(model_asset_path=str(MODELS / "face_landmarker.task")),
        running_mode=vision.RunningMode.IMAGE, num_faces=1, output_face_blendshapes=True)
    with vision.FaceLandmarker.create_from_options(opts) as det:
        res = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb_img)))
    assert res.face_landmarks, "yüz bulunamadı"
    h, w = rgb_img.shape[:2]
    lm = np.array([[p.x * w, p.y * h, p.z * w] for p in res.face_landmarks[0]], np.float64)
    bs = {b.category_name: round(b.score, 4) for b in res.face_blendshapes[0]}
    return lm, bs

lm0, _ = detect(rgb)
x0, y0 = lm0[:, 0].min(), lm0[:, 1].min(); x1, y1 = lm0[:, 0].max(), lm0[:, 1].max()
pad = 0.35 * max(x1 - x0, y1 - y0)
cx0, cy0 = int(max(0, x0 - pad)), int(max(0, y0 - pad)); cx1, cy1 = int(min(W, x1 + pad)), int(min(H, y1 + pad))
lm, bs = detect(rgb[cy0:cy1, cx0:cx1])
lm[:, 0] += cx0; lm[:, 1] += cy0
np.save(WORK / "landmarks.npy", lm)
save_json({"size": [W, H], "blendshapes": bs}, WORK / "analysis.json")
print("yüz kutusu", [round(v) for v in (x0, y0, x1, y1)], "tam kare ile kırpılmış fark (px, ort):",
      round(float(np.abs(lm[:, :2] - lm0[:, :2]).mean()), 2))
print({k: v for k, v in bs.items() if v > 0.15})

# --- Bölge haritası ---
names = ["background", "hair", "body_skin", "face_skin", "clothes", "others"]
seg_model = MODELS / "selfie_multiclass_256x256.tflite"
if not seg_model.exists():                                             # 16 MB; Git'e eklenmez, ilk çalıştırmada iner
    import urllib.request
    urllib.request.urlretrieve("https://storage.googleapis.com/mediapipe-models/image_segmenter/"
                               "selfie_multiclass_256x256/float32/latest/selfie_multiclass_256x256.tflite", seg_model)
opts = vision.ImageSegmenterOptions(
    base_options=mpt.BaseOptions(model_asset_path=str(seg_model)),
    running_mode=vision.RunningMode.IMAGE, output_confidence_masks=True, output_category_mask=False)
with vision.ImageSegmenter.create_from_options(opts) as seg:
    res = seg.segment(mp.Image(image_format=mp.ImageFormat.SRGB, data=np.ascontiguousarray(rgb)))
for name, m in zip(names, res.confidence_masks):
    a = cv2.resize(m.numpy_view().astype(np.float32), (W, H), interpolation=cv2.INTER_CUBIC)
    save_png(WORK / f"seg_{name}.png", np.clip(a * 255, 0, 255).astype(np.uint8))

# --- Önizleme ---
vis = img.copy()
for idx, col in ((LIPS_OUTER, (0, 0, 255)), (LIPS_INNER, (0, 255, 255)), (EYE_R, (0, 255, 0)), (EYE_L, (0, 255, 0)),
                 (BROW_R, (255, 0, 255)), (BROW_L, (255, 0, 255)), (FACE_OVAL, (255, 128, 0))):
    cv2.polylines(vis, [np.round(lm[idx, :2]).astype(np.int32)], True, col, 1, cv2.LINE_AA)
for idx in (IRIS_R, IRIS_L):
    c = lm[idx[0], :2]; r = np.linalg.norm(lm[idx[1:], :2] - c, axis=1).mean()
    cv2.circle(vis, tuple(np.round(c).astype(int)), int(round(r)), (255, 255, 0), 1, cv2.LINE_AA)
save_png(PREVIEW / "a01_landmarks.png", vis)
fx0, fy0, fx1, fy1 = int(x0 - 40), int(y0 - 40), int(x1 + 40), int(y1 + 40)
save_png(PREVIEW / "a01_landmarks_face.png", cv2.resize(vis[fy0:fy1, fx0:fx1], None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
seg = np.stack([load_png(WORK / f"seg_{n}.png") for n in names], -1).argmax(-1)
pal = np.array([[60, 60, 60], [40, 40, 200], [80, 200, 240], [120, 220, 120], [220, 140, 40], [200, 60, 200]], np.uint8)
save_png(PREVIEW / "a01_segments.png", cv2.addWeighted(img, .45, pal[seg], .55, 0))

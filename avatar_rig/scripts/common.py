"""Portreyi katmanlara ayıran hattın ortak yolları ve yardımcıları."""
from pathlib import Path
import json
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]            # avatar_rig/
PROJECT = ROOT.parent
SOURCE = PROJECT / "inputs" / "portrait.png"          # orijinal (salt okunur)
MODELS = PROJECT / "viseme_analysis" / "models"
WORK = ROOT / "work"                                   # ara çıktılar (Git dışında)
LAYERS = ROOT / "layers"                               # teslim edilen katmanlar
PREVIEW = ROOT / "preview"
for d in (WORK, LAYERS, PREVIEW):
    d.mkdir(exist_ok=True)


def read_source():
    """BGR uint8."""
    img = cv2.imdecode(np.fromfile(str(SOURCE), np.uint8), cv2.IMREAD_COLOR)
    assert img is not None, SOURCE
    return img


def save_png(path, img):
    ok, buf = cv2.imencode(".png", img, [cv2.IMWRITE_PNG_COMPRESSION, 9])
    assert ok
    buf.tofile(str(path))


def load_png(path, flags=cv2.IMREAD_UNCHANGED):
    return cv2.imdecode(np.fromfile(str(path), np.uint8), flags)


def save_json(obj, path):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def smoothstep(x, lo, hi):
    t = np.clip((x - lo) / (hi - lo), 0, 1)
    return t * t * (3 - 2 * t)


# MediaPipe FaceMesh (478 nokta) bölge indeksleri
LIPS_OUTER = [61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291, 375, 321, 405, 314, 17, 84, 181, 91, 146]
LIPS_INNER = [78, 191, 80, 81, 82, 13, 312, 311, 310, 415, 308, 324, 318, 402, 317, 14, 87, 178, 88, 95]
UPPER_LIP = [61, 185, 40, 39, 37, 0, 267, 269, 270, 409, 291, 308, 415, 310, 311, 312, 13, 82, 81, 80, 191, 78]
LOWER_LIP = [61, 146, 91, 181, 84, 17, 314, 405, 321, 375, 291, 308, 324, 318, 402, 317, 14, 87, 178, 88, 95, 78]
EYE_R = [33, 246, 161, 160, 159, 158, 157, 173, 133, 155, 154, 153, 145, 144, 163, 7]        # görüntüde solda
EYE_L = [263, 466, 388, 387, 386, 385, 384, 398, 362, 382, 381, 380, 374, 373, 390, 249]     # görüntüde sağda
EYE_R_UPPER = [33, 246, 161, 160, 159, 158, 157, 173, 133]
EYE_R_LOWER = [33, 7, 163, 144, 145, 153, 154, 155, 133]
EYE_L_UPPER = [263, 466, 388, 387, 386, 385, 384, 398, 362]
EYE_L_LOWER = [263, 249, 390, 373, 374, 380, 381, 382, 362]
IRIS_R = [468, 469, 470, 471, 472]   # merkez + 4 kenar
IRIS_L = [473, 474, 475, 476, 477]
BROW_R = [70, 63, 105, 66, 107, 55, 65, 52, 53, 46]
BROW_L = [300, 293, 334, 296, 336, 285, 295, 282, 283, 276]
FACE_OVAL = [10, 338, 297, 332, 284, 251, 389, 356, 454, 323, 361, 288, 397, 365, 379, 378, 400, 377, 152,
             148, 176, 149, 150, 136, 172, 58, 132, 93, 234, 127, 162, 21, 54, 103, 67, 109]
JAW = [234, 93, 132, 58, 172, 136, 150, 149, 176, 148, 152, 377, 400, 378, 379, 365, 397, 288, 361, 323, 454]


def pull_push(color, weight):
    """Bilinen pikselleri (weight>0) koruyup boşlukları çok ölçekli, yumuşak biçimde doldurur.
    color: HxWxC float32 (çarpılmamış), weight: HxW float32 [0,1]."""
    def rec(c, w):
        h, wd = w.shape
        if min(h, wd) <= 2:
            return c / np.maximum(w, 1e-6)[..., None]
        c2, w2 = cv2.pyrDown(c), cv2.pyrDown(w)
        up = cv2.pyrUp(rec(c2, w2), dstsize=(wd, h))
        return c + (1 - w)[..., None] * up
    w = np.clip(weight.astype(np.float32), 0, 1)
    return rec(color.astype(np.float32) * w[..., None], w)


def checker(h, w, cell=16, a=205, b=245):
    yy, xx = np.mgrid[:h, :w]
    return np.where(((yy // cell + xx // cell) % 2)[..., None] == 0, a, b).astype(np.float32).repeat(3, -1)


def over(fg, alpha, bg):
    """fg, bg: float32 HxWx3; alpha: HxW [0,1]."""
    return fg * alpha[..., None] + bg * (1 - alpha[..., None])

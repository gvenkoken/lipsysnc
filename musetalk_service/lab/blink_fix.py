"""Altlık videodaki boyanmış göz kırpmalarını, verilen yarı kapalı / kapalı göz resimleriyle yeniden kurar.
python blink_fix.py <video> <model> <ref_open.png> <half.png> <closed.png> <out.mp4> <debug_dir>"""
import sys, subprocess, cv2, numpy as np, mediapipe as mp
from mediapipe.tasks import python as mpp
from mediapipe.tasks.python import vision
video, model, p_open, p_half, p_closed, out, dbg = sys.argv[1:8]
SEQ = [0.5, 1, 1, 1, 0.75, 0.5, 0.3, 0.12]          # göz kapağı durumu: 0 açık, 0.5 yarı, 1 kapalı (30 fps kare başına)
lmk = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(base_options=mpp.BaseOptions(model_asset_path=model)))
def land(im):
    r = lmk.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=cv2.cvtColor(im, cv2.COLOR_BGR2RGB))); h, w = im.shape[:2]
    return np.array([[q.x * w, q.y * h] for q in r.face_landmarks[0]], np.float32)
cap = cv2.VideoCapture(video); fps = cap.get(cv2.CAP_PROP_FPS); frames = []
while True:
    ok, f = cap.read()
    if not ok: break
    frames.append(f)
N = len(frames); H, W = frames[0].shape[:2]
ear = []
for f in frames:
    L = land(f); ear.append(((L[145, 1] - L[159, 1]) / (L[133, 0] - L[33, 0]) + (L[374, 1] - L[386, 1]) / (L[263, 0] - L[362, 0])) / 2)
ear = np.array(ear); med = np.median(ear); bad = ear < 0.955 * med
bad = np.convolve(bad.astype(float), np.ones(3), 'same') > 0
wins = []; i = 0
while i < N:
    if bad[i]:
        j = i
        while j < N and bad[j]: j += 1
        wins.append((i, j - 1)); i = j
    else: i += 1
print('kare', N, 'fps', fps, 'acik goz orani', round(float(med), 3), 'pencereler', wins)

O, Hh, C = cv2.imread(p_open), cv2.imread(p_half), cv2.imread(p_closed)
LO = land(O)
def eye_mask(L, grow=1.0):
    m = np.zeros((H, W), np.float32)
    for a, b in ((33, 133), (362, 263)):
        c = (L[a] + L[b]) / 2; w = abs(L[b, 0] - L[a, 0])
        cx, cy = c[0], c[1] - 0.06 * w; hw, hh = 0.74 * w * grow, 0.40 * w * grow
        cv2.rectangle(m, (int(cx - hw), int(cy - hh)), (int(cx + hw), int(cy + hh)), 1.0, -1)
    return m
core = eye_mask(LO)                                   # yapıştırma alanı (iki göz)
paste = cv2.GaussianBlur(cv2.erode(core, np.ones((5, 5), np.uint8)), (0, 0), 7)
paste = np.clip(paste * 1.25, 0, 1)
x1, x2 = int(LO[33, 0] - 110), int(LO[263, 0] + 110); y1, y2 = int(LO[33, 1] - 120), int(LO[33, 1] + 110)
band = np.zeros((H, W), np.uint8); band[y1:y2, x1:x2] = 255
reg = band.copy(); reg[cv2.dilate(eye_mask(LO, 1.15), np.ones((9, 9), np.uint8)) > 0] = 0      # hizalama alanı: göz çevresi, göz hariç
gray = lambda im: cv2.cvtColor(im, cv2.COLOR_BGR2GRAY).astype(np.float32)
crit = (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 300, 1e-7)
def ecc(tmpl, img, mask, mode=cv2.MOTION_EUCLIDEAN):
    """img -> tmpl koordinatlarına taşıyan dönüşüm (tmpl(x) ~ img(Wx))."""
    Wm = np.eye(2, 3, dtype=np.float32)
    cc, Wm = cv2.findTransformECC(gray(tmpl), gray(img), Wm, mode, crit, mask, 5)
    return cc, Wm
def lowfix(src, dst, ring):
    """src'nin düşük frekanslı rengini dst'ye uydur; fark yalnızca ring bölgesinden öğrenilir, içeri doğru yayılır."""
    d = (dst.astype(np.float32) - src.astype(np.float32)) * ring[..., None]
    num = cv2.GaussianBlur(d, (0, 0), 14); den = cv2.GaussianBlur(ring, (0, 0), 14)[..., None] + 1e-4
    return np.clip(src.astype(np.float32) + num / den, 0, 255)
ring = ((cv2.dilate(core, np.ones((61, 61), np.uint8)) > 0) & (cv2.dilate(core, np.ones((13, 13), np.uint8)) == 0)).astype(np.float32)
stills = {}
for name, im in (('half', Hh), ('closed', C)):
    cc, Wm = ecc(O, im, reg, cv2.MOTION_AFFINE)
    al = cv2.warpAffine(im, Wm, (W, H), flags=cv2.INTER_LANCZOS4 | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)
    al = cv2.GaussianBlur(al, (0, 0), 0.7)
    stills[name] = lowfix(al, O, ring); print(name, 'hizalama cc %.4f' % cc, 'oteleme', np.round(Wm[:, 2], 2).tolist(), 'kalan fark (halka)', round(float((np.abs(stills[name] - O).mean(2) * ring).sum() / ring.sum()), 2))
stills['open'] = O.astype(np.float32)
def state(s):
    if s <= 0: return stills['open']
    if s < 0.5: a = s / 0.5; return (1 - a) * stills['open'] + a * stills['half']
    if s < 1: a = (s - 0.5) / 0.5; return (1 - a) * stills['half'] + a * stills['closed']
    return stills['closed']
outf = [f.copy() for f in frames]; sheet = []
for (a, b) in wins:
    base = max(0, a - 2)                                # penceredeki baş duruşuna en yakın temiz kare
    cc0, T0 = ecc(frames[base], O, band, cv2.MOTION_AFFINE)   # referans -> temiz kare
    for k, fi in enumerate(range(a, b + 1)):
        s = SEQ[k] if k < len(SEQ) else 0.0
        cc1, T1 = ecc(frames[fi], frames[base], reg_local := cv2.warpAffine(reg, T0, (W, H), flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP), cv2.MOTION_EUCLIDEAN)
        A0 = np.vstack([T0, [0, 0, 1]]); A1 = np.vstack([T1, [0, 0, 1]]); T = (A0 @ A1)[:2].astype(np.float32)   # referans -> kare fi
        patch = cv2.warpAffine(state(s).astype(np.float32), T, (W, H), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)
        m = cv2.warpAffine(paste, T, (W, H), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        r = cv2.warpAffine(ring, T, (W, H), flags=cv2.INTER_NEAREST | cv2.WARP_INVERSE_MAP)
        patch = lowfix(patch, frames[fi], r)
        outf[fi] = np.clip(patch * m[..., None] + frames[fi].astype(np.float32) * (1 - m[..., None]), 0, 255).astype(np.uint8)
        print(f'  kare {fi} s={s:.2f} cc {cc0:.3f}/{cc1:.4f} kayma {np.round(T[:, 2] - T0[:, 2], 2).tolist()}')
    for fi in range(a - 1, b + 2):
        c = lambda im: im[y1 + 40:y2 - 20, x1 + 40:x2 - 40]
        sheet.append(np.vstack([c(frames[fi]), c(outf[fi])]))
rows = [np.hstack(sheet[i:i + 7]) for i in range(0, len(sheet) - len(sheet) % 7, 7)]
cv2.imwrite(dbg + '/blink_before_after.png', np.vstack(rows))
cv2.imwrite(dbg + '/mask.png', (np.clip(paste, 0, 1)[y1:y2, x1:x2, None] * O[y1:y2, x1:x2]).astype(np.uint8))
enc = subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{W}x{H}', '-r', str(fps), '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'slow', '-crf', '6', '-pix_fmt', 'yuv420p', out], stdin=subprocess.PIPE)
for f in outf: enc.stdin.write(f.tobytes())
enc.stdin.close(); enc.wait(); print('yazildi', out, 'kare', len(outf))

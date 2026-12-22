"""Quality analysis of an avatar_lab render made with --dump. cwd = MuseTalk.
usage: analyze.py <avatar_id> <run_dir> <audio.wav>
Every output frame i is compared with its own source frame k = cycle[i % L] (still image: k = 0).
  sync      : DWPose inner-lip opening vs audio RMS envelope (best-lag Pearson r; lag in frames)
  mouth     : opening in speech vs silence, silence jitter
  sharpness : Laplacian variance of generated lower-face skin / mouth vs the same region of the source frame
  color     : mean per-channel shift and MAE of generated skin vs source frame (mouth excluded)
  flicker   : extra frame-to-frame change vs the source video's own change (skin / seam band, silence frames)
"""
import json, os, sys
import numpy as np, cv2, soundfile as sf
sys.path.insert(0, os.getcwd()); sys.path.insert(0, os.path.expanduser("~/audit"))
from mmpose.apis import inference_topdown
from mmpose.structures import merge_data_samples
from musetalk.utils.preprocessing import model as dwpose
from avatar_lab import load_avatar

aid, run, wav = sys.argv[1:4]
av = load_avatar(aid); frames, cyc = av["frames"], av["cycle"]
xs, ys, xe, ye = json.load(open(os.path.join(run, "dump.json")))["dump_box"]
crops = np.load(os.path.join(run, "crops.npy"), mmap_mode="r"); N = len(crops)
src = lambda i: frames[cyc[i % len(cyc)]][ys:ye, xs:xe]
kof = lambda i: cyc[i % len(cyc)]

def lm(img): return merge_data_samples(inference_topdown(dwpose, np.ascontiguousarray(img))).pred_instances.keypoints[0][23:91]
L = np.stack([lm(crops[i]) for i in range(N)])
L0 = av["lm68"][0] - np.array([xs, ys], np.float32)
eye = np.linalg.norm(L0[36] - L0[45])
open_ = np.linalg.norm(L[:, 62] - L[:, 66], axis=1) / eye

y, sr = sf.read(wav); y = y if y.ndim == 1 else y.mean(1)
hop = sr / 25.0
rms = np.array([np.sqrt(np.mean(y[int(i * hop):int((i + 1) * hop)] ** 2) + 1e-12) for i in range(N)])
db = 20 * np.log10(rms); speech = db > np.percentile(db, 10) + 12; sil = ~speech
env = np.log(rms + 1e-4)
def corr(a, b): return float(np.corrcoef(a, b)[0, 1])
cs = {k: corr(open_[max(0, k):N + min(0, k)], env[max(0, -k):N - max(0, k)]) for k in range(-8, 9)}
best = max(cs, key=cs.get)

def regions(i):
    k = kof(i); m = np.zeros((ye - ys, xe - xs), np.uint8)
    cx1, cy1, _, _ = av["crop_boxes"][k]; s = av["masks"][k]; x, y_ = cx1 - xs, cy1 - ys
    X0, Y0, X1, Y1 = max(0, x), max(0, y_), min(m.shape[1], x + s.shape[1]), min(m.shape[0], y_ + s.shape[0])
    if X1 > X0 and Y1 > Y0: m[Y0:Y1, X0:X1] = s[Y0 - y_:Y1 - y_, X0 - x:X1 - x]
    l = av["lm68"][k] - np.array([xs, ys], np.float32); mx = l[48:60]; e = np.linalg.norm(l[36] - l[45]); pad = int(e * 0.25)
    mb = np.zeros_like(m, bool)
    mb[max(0, int(mx[:, 1].min()) - pad):int(mx[:, 1].max()) + pad, max(0, int(mx[:, 0].min()) - pad):int(mx[:, 0].max()) + pad] = True
    inner = m > 200
    return inner & ~mb, mb & inner, (m > 30) & (m <= 200)

def lapvar(img, msk): return float(cv2.Laplacian(cv2.cvtColor(np.ascontiguousarray(img), cv2.COLOR_BGR2GRAY), cv2.CV_64F)[msk].var())
idx = [i for i in np.linspace(0, N - 1, 120).astype(int) if speech[i]][:60]
rs = [regions(i) for i in idx]
sk = np.mean([lapvar(crops[i], r[0]) / lapvar(src(i), r[0]) for i, r in zip(idx, rs)])
mo = np.mean([lapvar(crops[i], r[1]) / lapvar(src(i), r[1]) for i, r in zip(idx, rs)])
col = np.mean([crops[i][r[0]].astype(np.float32).mean(0) - src(i)[r[0]].astype(np.float32).mean(0) for i, r in zip(idx, rs)], 0)
mae = np.mean([np.abs(crops[i][r[0]].astype(np.float32) - src(i)[r[0]].astype(np.float32)).mean() for i, r in zip(idx, rs)])
def flick(sel, which):
    v = []
    for i in sel[:300]:
        r = regions(i)[which]
        do = crops[i][r].astype(np.int16) - crops[i - 1][r].astype(np.int16)
        ds = src(i)[r].astype(np.int16) - src(i - 1)[r].astype(np.int16)
        v.append(np.abs(do - ds).mean())
    return round(float(np.mean(v)), 3) if v else None
sp_i = [i for i in range(1, N) if speech[i] and speech[i - 1]]
M = dict(frames=N, avatar_frames=len(frames),
         sync=dict(best_lag_frames=best, r_best=round(cs[best], 3), r_lag0=round(cs[0], 3)),
         mouth_open=dict(speech_mean=round(float(open_[speech].mean()), 3), silence_mean=round(float(open_[sil].mean()), 3),
                         p95=round(float(np.percentile(open_, 95)), 3), silence_jitter=round(float(np.abs(np.diff(open_))[sil[1:]].mean()), 4)),
         sharpness=dict(skin_ratio_vs_source=round(float(sk), 3), mouth_ratio_vs_source=round(float(mo), 3)),
         color=dict(skin_mean_shift_bgr=[round(float(c), 2) for c in col], skin_mae=round(float(mae), 2)),
         flicker_extra=dict(skin_speech=flick(sp_i, 0), seam_band_speech=flick(sp_i, 2)))
json.dump(M, open(os.path.join(run, "metrics.json"), "w"), indent=2)
np.save(os.path.join(run, "mouth_open.npy"), open_)

top = np.argsort(-open_)[:3].tolist(); mid = [int(np.argsort(np.abs(open_ - np.median(open_[speech])))[0])]
low = [int(np.where(sil)[0][len(np.where(sil)[0]) // 2])] if sil.any() else []
sel = top + mid + low
def lab(img, t):
    img = np.ascontiguousarray(img).copy(); cv2.putText(img, t, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 255), 2); return img
h = 420
cv2.imwrite(os.path.join(run, "sheet.png"), np.hstack([lab(cv2.resize(src(0), (h, int(h * (ye - ys) / (xe - xs)))), "source")] +
            [lab(cv2.resize(np.ascontiguousarray(crops[i]), (h, int(h * (ye - ys) / (xe - xs)))), f"f{i} o={open_[i]:.2f}") for i in sel]))
mx = L0[48:60]; pad = int(eye * 0.5)
y0, y1, x0, x1 = int(mx[:, 1].min()) - pad, int(mx[:, 1].max()) + pad, int(mx[:, 0].min()) - pad, int(mx[:, 0].max()) + pad
mz = lambda im: cv2.resize(np.ascontiguousarray(im)[max(0, y0):y1, max(0, x0):x1], (360, int(360 * (y1 - y0) / (x1 - x0))), interpolation=cv2.INTER_CUBIC)
cv2.imwrite(os.path.join(run, "mouth.png"), np.hstack([lab(mz(src(0)), "source")] + [lab(mz(crops[i]), f"f{i}") for i in sel]))
json.dump(dict(sel=sel), open(os.path.join(run, "sel.json"), "w"))
print(json.dumps(M, indent=2))

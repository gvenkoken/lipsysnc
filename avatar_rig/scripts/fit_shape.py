# Dudak şekli sınıflandırıcısını (yuvarlak / nötr / yayvan) kayıtlı cümlelerden öğrenir; çıktı web/src/avatar/spectral.ts
# içindeki SHAPE_WEIGHTS satırlarıdır. Depo kökünden çalıştırılır:
#   viseme_analysis/.venv/Scripts/python avatar_rig/scripts/fit_shape.py
# Aynı sesin (`ash`) iki kaynağı birlikte öğrenilir, çünkü ağız ikisini de izler:
#   tts  : yazılı sohbetin sesi (TTS)      -> viseme_analysis/out_v2/calib (wav, 24 kHz)
#   canlı: canlı konuşmanın sesi (WebRTC)  -> avatar_rig/calib_live (Opus .webm)
# Canlı kayıtlarda Whisper kelime zamanları sesin ~60 ms önünde kalır (şekil–harf uyumu bu kaydırmada en yüksek); etiketler o kadar ötelenir.
import json, wave, av, numpy as np
from scipy.signal import resample_poly
from scipy.optimize import minimize
N, SR, FPS = 2048, 48000, 60; win = np.blackman(N); freqs = np.fft.rfftfreq(N, 1 / SR)
EDGES = [150, 300, 450, 600, 800, 1000, 1250, 1500, 1800, 2200, 2700, 3300, 4000]
VOW = "aeıioöuü"; CLS = {"o": 0, "ö": 0, "u": 0, "ü": 0, "a": 1, "ı": 1, "e": 2, "i": 2}   # 0 yuvarlak, 1 nötr, 2 yayvan
SETS = [("tts", "viseme_analysis/out_v2/calib/", 0.0, 0.4), ("canlı", "avatar_rig/calib_live/", 0.06, 0.6)]   # ad, klasör, etiket kaydırması (sn), eğitimdeki pay
band = lambda P, lo, hi: P[(freqs >= lo) & (freqs < hi)].sum()


def audio(folder, item):
    """48 kHz tek kanal ses."""
    if "wav" in item:
        w = wave.open(folder + item["wav"]); x = np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float64) / 32768
        return resample_poly(x, SR // w.getframerate(), 1) if w.getframerate() != SR else x
    rs = av.AudioResampler(format="s16", layout="mono", rate=SR)
    return np.concatenate([g.to_ndarray().ravel() for f in av.open(folder + item["audio"]).decode(audio=0) for g in rs.resample(f)]).astype(np.float64) / 32768


X, Y, G, V = [], [], [], []                                                # öznitelik, sınıf, kayıt, ses
for vi, (voice, folder, shift, _) in enumerate(SETS):
    for gi, it in enumerate(json.load(open(folder + "dataset.json", encoding="utf-8"))["items"]):
        x = audio(folder, it)
        for wd in it["words"]:
            L = [c for c in wd["word"].lower().replace("i̇", "i") if c.isalpha()]
            if not L: continue
            wt = np.array([1.5 if c in VOW else 1.0 for c in L]); ed = wd["start"] + shift + (wd["end"] - wd["start"]) * np.r_[0, np.cumsum(wt)] / wt.sum()
            for i, c in enumerate(L):
                if c not in CLS: continue
                mid = (ed[i] + ed[i + 1]) / 2; half = (ed[i + 1] - ed[i]) * 0.2
                for t in np.arange(mid - half, mid + half + 1e-6, 1 / FPS):
                    e = int(t * SR)
                    if e < N or e > len(x): continue
                    seg = x[e - N:e]
                    if np.sqrt((seg[-1024:] ** 2).mean()) < 0.015: continue
                    P = np.abs(np.fft.rfft(seg * win) / N) ** 2
                    f = np.array([band(P, EDGES[k], EDGES[k + 1]) for k in range(12)]); f = np.log10(f + 1e-4 * f.sum() + 1e-15); f -= f.mean()
                    X.append(f); Y.append(CLS[c]); G.append(gi); V.append(vi)
X, Y, G, V = np.array(X), np.array(Y), np.array(G), np.array(V)
share = np.array([s[3] for s in SETS]); SW = (share / np.bincount(V, minlength=len(SETS)))[V] * len(Y)   # sesler eğitimde sabit pay alır


def fit(X, Y, sw, l2=0.02):
    n, d = X.shape; T = np.eye(3)[Y]; cw = (len(Y) / (3 * np.bincount(Y, minlength=3)))[Y] * sw
    def loss(w):
        W = w.reshape(3, d + 1); Z = X @ W[:, :d].T + W[:, d]; Z -= Z.max(1, keepdims=True); P = np.exp(Z); P /= P.sum(1, keepdims=True)
        g = ((P - T) * cw[:, None]) / n; return -(cw * np.log(P[np.arange(n), Y] + 1e-12)).mean() + l2 * (W[:, :d] ** 2).sum(), np.c_[g.T @ X + 2 * l2 * W[:, :d], g.sum(0)].ravel()
    return minimize(loss, np.zeros(3 * (d + 1)), jac=True, method="L-BFGS-B").x.reshape(3, d + 1)


pred = np.zeros_like(Y)
for k in range(5):                                                          # kayıt bazında 5 kat çapraz doğrulama
    te = G % 5 == k; W = fit(X[~te], Y[~te], SW[~te]); pred[te] = (X[te] @ W[:, :-1].T + W[:, -1]).argmax(1)
for vi, (voice, *_) in enumerate(SETS):
    m = V == vi; p, y = pred[m], Y[m]
    print(f"{voice}: kare {m.sum()} dağılım {np.bincount(y, minlength=3)} | doğruluk %{100 * (p == y).mean():.0f} | sınıf başına isabet (yuvarlak, nötr, yayvan)",
          [f"%{100 * (p[y == c] == c).mean():.0f}" for c in range(3)], f"| ters hata (yuvarlak<->yayvan) %{100 * (np.abs(p - y) == 2).mean():.0f}")
print(json.dumps(dict(edges=EDGES, weights=np.round(fit(X, Y, SW), 3).tolist())))

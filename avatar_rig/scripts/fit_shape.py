import json, wave, numpy as np
from scipy.signal import resample_poly
from scipy.optimize import minimize
D = "viseme_analysis/out_v2/calib/"; ds = json.load(open(D + "dataset.json", encoding="utf-8"))
N, SR, FPS = 2048, 48000, 60; win = np.blackman(N); freqs = np.fft.rfftfreq(N, 1 / SR)
EDGES = [150, 300, 450, 600, 800, 1000, 1250, 1500, 1800, 2200, 2700, 3300, 4000]
VOW = "aeıioöuü"; CLS = {"o": 0, "ö": 0, "u": 0, "ü": 0, "a": 1, "ı": 1, "e": 2, "i": 2}   # 0 yuvarlak, 1 nötr, 2 yayvan
X, Y, G, RULE = [], [], [], []
band = lambda P, lo, hi: P[(freqs >= lo) & (freqs < hi)].sum()
for gi, it in enumerate(ds["items"]):
    w = wave.open(D + it["wav"]); x = resample_poly(np.frombuffer(w.readframes(w.getnframes()), np.int16).astype(np.float64) / 32768, 2, 1)
    for wd in it["words"]:
        L = [c for c in wd["word"].lower() if c.isalpha()]
        if not L: continue
        wt = np.array([1.5 if c in VOW else 1.0 for c in L]); ed = wd["start"] + (wd["end"] - wd["start"]) * np.r_[0, np.cumsum(wt)] / wt.sum()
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
                X.append(f); Y.append(CLS[c]); G.append(gi)
                f1 = (freqs >= 250) & (freqs < 1000); c1 = (freqs[f1] * P[f1]).sum() / P[f1].sum(); mh = np.log10((band(P, 900, 1500) + 1e-12) / (band(P, 1700, 3200) + 1e-12))
                ss = lambda v, a, b: (lambda t: t * t * (3 - 2 * t))(np.clip((v - a) / (b - a), 0, 1))
                sh = ss(-mh, .2, .9) - ss(mh, .2, .8) * (1 - ss(c1, 450, 505)); RULE.append(0 if sh < -.42 else 2 if sh > .42 else 1)
X, Y, G, RULE = np.array(X), np.array(Y), np.array(G), np.array(RULE)
def fit(X, Y, l2=0.02):
    n, d = X.shape; T = np.eye(3)[Y]; cw = (len(Y) / (3 * np.bincount(Y, minlength=3)))[Y]
    def loss(w):
        W = w.reshape(3, d + 1); Z = X @ W[:, :d].T + W[:, d]; Z -= Z.max(1, keepdims=True); P = np.exp(Z); P /= P.sum(1, keepdims=True)
        g = ((P - T) * cw[:, None]) / n; return -(cw * np.log(P[np.arange(n), Y] + 1e-12)).mean() + l2 * (W[:, :d] ** 2).sum(), np.c_[g.T @ X + 2 * l2 * W[:, :d], g.sum(0)].ravel()
    return minimize(loss, np.zeros(3 * (d + 1)), jac=True, method="L-BFGS-B").x.reshape(3, d + 1)
pred = np.zeros_like(Y)
for k in range(5):
    te = G % 5 == k; W = fit(X[~te], Y[~te]); pred[te] = (X[te] @ W[:, :-1].T + W[:, -1]).argmax(1)
def rep(name, p):
    print(name, "doğruluk %.0f%%" % (100 * (p == Y).mean()), "| sınıf başına isabet (yuvarlak, nötr, yayvan):", ["%.0f%%" % (100 * (p[Y == c] == c).mean()) for c in range(3)],
          "| ters hata (yuvarlak<->yayvan) %.0f%%" % (100 * (np.abs(p - Y) == 2).mean()))
print("kare", len(Y), "dağılım", np.bincount(Y)); rep("mevcut kural  ", RULE); rep("öğrenilmiş (5 kat çapraz)", pred)
W = fit(X, Y); print(json.dumps(dict(edges=EDGES, weights=np.round(W, 3).tolist())))

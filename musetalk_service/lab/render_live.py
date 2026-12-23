"""Render a wav through the live engine without the real-time clock, and score the generated mouth zone
against the untouched base frames. Uses the same generate / gate / compose code as the service, so it is
the place to compare settings before they go live. cwd must be ~/avatar-service/MuseTalk.

  python render_live.py --audio x.wav --out y.mp4 [--seconds 28] [--lead 2] [live_server.py options]
"""
import argparse, json, os, subprocess, sys, time
import numpy as np, cv2, torch

sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import live_server as ls  # noqa: E402


def zones(lm, mw):
    c = lm[48:60].mean(0)
    return {"yanak": [(lm[48, 0] - 0.45 * mw, c[1]), (lm[54, 0] + 0.45 * mw, c[1])], "ustdudak": [(c[0], c[1] - 0.36 * mw)],
            "agizyani": [(lm[48, 0] - 0.2 * mw, c[1] - 0.12 * mw), (lm[54, 0] + 0.2 * mw, c[1] - 0.12 * mw)],
            "cene": [(c[0], c[1] + 0.62 * mw)], "ceneyan": [(lm[48, 0] - 0.1 * mw, c[1] + 0.5 * mw), (lm[54, 0] + 0.1 * mw, c[1] + 0.5 * mw)]}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--audio", required=True); p.add_argument("--out", required=True)
    p.add_argument("--seconds", type=float, default=28.0); p.add_argument("--lead", type=float, default=2.0)
    p.add_argument("--view", type=int, default=350, help="width the picture is shown at; sharpness is also scored at that size")
    o, rest = p.parse_known_args()
    a = ls.parse_args(rest)
    import soundfile as sf, pickle
    y, sr = sf.read(o.audio, dtype="int16"); y = (y if y.ndim == 1 else y[:, 0])[: int(sr * o.seconds)]
    t0 = time.time(); eng = ls.Engine(a); ls.warmup(eng, a); load_s = time.time() - t0
    lm68 = pickle.load(open(os.path.join(ls.ROOT, "avatars", a.avatar, "avatar.pkl"), "rb"))["lm68"]
    u = ls.Utterance(0, sr); u.add(y); u.flush(); n = u.total(); ids = list(range(n)); w = u.gate(ids, a)
    yp = np.pad(u.y16, (0, n * ls.S16 - len(u.y16))).reshape(n, ls.S16); db = 20 * np.log10(np.sqrt((yp ** 2).mean(1)) + 1e-9)
    quiet = np.convolve((db < db.max() - 35).astype(float), np.ones(5), "same") >= 5       # well inside a pause
    feats = eng.whisper_feats(u.y16); lead = int(o.lead * ls.FPS); u.P0 = lead
    enc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{eng.W}x{eng.H}", "-r", str(ls.FPS), "-i", "-",
                            "-itsoffset", str(o.lead), "-i", o.audio, "-t", str(o.lead + n / ls.FPS + 1), "-vf", f"scale=-2:{a.out_h}" if a.out_h else "null",
                            "-c:v", "libx264", "-preset", "veryfast", "-crf", "12", "-pix_fmt", "yuv420p", "-c:a", "aac", o.out], stdin=subprocess.PIPE)
    lab = lambda im: cv2.cvtColor(im, cv2.COLOR_BGR2LAB).astype(np.float32)
    acc = {}; t_gen = t_cmp = 0.0; ngen = 0
    for i in range(lead): enc.stdin.write(eng.frames[eng.cycle[i % eng.L]].tobytes())
    for s in range(0, n, a.batch):
        b = ids[s:s + a.batch]; gen = [i for i in b if w[i] > 0]; faces = {}
        if gen:
            t = time.perf_counter()
            faces = dict(zip(gen, eng.generate(eng.prompts(feats, gen), [lead + i for i in gen]))); torch.cuda.synchronize()
            t_gen += time.perf_counter() - t; ngen += len(gen)
        for i in b:
            t = time.perf_counter(); fr = eng.compose(faces.get(i), lead + i, w[i]); t_cmp += time.perf_counter() - t
            enc.stdin.write(fr.tobytes())
            if w[i] >= 0.999:
                k = eng.cycle[(lead + i) % eng.L]; base = eng.frames[k]; lm = lm68[k]; mw = lm[48:60, 0].max() - lm[48:60, 0].min(); r = int(0.11 * mw)
                x1, y1, x2, y2 = [int(v) for v in (lm[:, 0].min() - mw, lm[:, 1].min(), lm[:, 0].max() + mw, lm[:, 1].max() + mw)]
                x1, y1 = max(0, x1), max(0, y1); la, lb = lab(fr[y1:y2, x1:x2]), lab(base[y1:y2, x1:x2])
                ga, gb = cv2.Laplacian(la[..., 0], cv2.CV_32F), cv2.Laplacian(lb[..., 0], cv2.CV_32F)
                f = o.view / eng.W; sm = lambda im: cv2.Laplacian(cv2.resize(im[..., 0], None, fx=f, fy=f, interpolation=cv2.INTER_AREA), cv2.CV_32F)
                sa, sb = sm(la), sm(lb); rs = max(2, int(round(r * f)))
                for name, pts in zones(lm, mw).items():
                    for (cx, cy) in pts:
                        cx, cy = int(cx) - x1, int(cy) - y1; sl = (slice(cy - r, cy + r), slice(cx - r, cx + r))
                        acc.setdefault(name + ("|sus" if quiet[i] else "|konus"), []).append(list((la[sl].reshape(-1, 3).mean(0) - lb[sl].reshape(-1, 3).mean(0)) * [100 / 255, 1, 1]) + [ga[sl].var(), gb[sl].var(), sa[int(cy * f) - rs:int(cy * f) + rs, int(cx * f) - rs:int(cx * f) + rs].var(), sb[int(cy * f) - rs:int(cy * f) + rs, int(cx * f) - rs:int(cx * f) + rs].var()])
    for i in range(ls.FPS): enc.stdin.write(eng.frames[eng.cycle[(lead + n + i) % eng.L]].tobytes())
    enc.stdin.close(); enc.wait()
    res = dict(out=o.out, avatar=a.avatar, frames=n, generated=ngen, flips=int((np.diff((w > 0.5).astype(int)) != 0).sum()), load_s=round(load_s, 1),
               gen_fps=round(ngen / max(t_gen, 1e-6), 1), compose_ms=round(1000 * t_cmp / n, 2), tone_abs=round(getattr(eng, "tone_abs", 0.0), 2),
               settings={k: getattr(a, k) for k in ("detail", "detail_rx", "detail_ry", "detail_dy", "detail_sigma", "tone", "tone_sigma")}, zones={})
    res["pause_frames"] = int(sum(1 for i in ids if w[i] >= 0.999 and quiet[i]))
    for name, v in sorted(acc.items()):
        v = np.array(v); d = v[:, :3]
        res["zones"][name] = dict(dL=round(float(d[:, 0].mean()), 2), da=round(float(d[:, 1].mean()), 2), db=round(float(d[:, 2].mean()), 2),
                                  dE_mean=round(float(np.linalg.norm(d, axis=1).mean()), 2), sharp=round(float(v[:, 3].mean() / v[:, 4].mean()), 2), sharp_view=round(float(v[:, 5].mean() / v[:, 6].mean()), 2))
    print(json.dumps(res, ensure_ascii=False))


if __name__ == "__main__":
    main()

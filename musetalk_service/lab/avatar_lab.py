"""MuseTalk avatar lab (audit/experiments). cwd must be ~/avatar-service/MuseTalk.
Writes only under ~/audit.
  prep   : build an avatar from a still image (--img) or an idle video (--video)
  render : pipelined realtime render (GPU thread -> CPU blend thread -> ffmpeg)
"""
import argparse, json, os, pickle, queue, subprocess, sys, threading, time, glob
import numpy as np, cv2, torch

sys.path.insert(0, os.getcwd())
torch.set_grad_enabled(False)
DEV = torch.device("cuda:0")
ROOT = os.path.expanduser("~/audit")


# ----------------------------------------------------------------------------- prep
def blend_mask(fp, frame, bbox, mode, blur_ratio, upper_ratio, expand=1.5):
    """musetalk.utils.blending.get_image_prepare_material with tunable blur / upper ratio."""
    from PIL import Image
    from musetalk.utils.blending import get_crop_box, face_seg
    body = Image.fromarray(frame[:, :, ::-1])
    x, y, x1, y1 = bbox
    crop_box, _ = get_crop_box(bbox, expand)
    xs, ys, _, _ = crop_box
    face_large = body.crop(crop_box)
    W = face_large.size
    seg = face_seg(face_large, mode=mode, fp=fp)
    small = seg.crop((x - xs, y - ys, x1 - xs, y1 - ys))
    m = Image.new("L", W, 0); m.paste(small, (x - xs, y - ys, x1 - xs, y1 - ys))
    top = int(W[1] * upper_ratio)
    mm = Image.new("L", W, 0); mm.paste(m.crop((0, top, W[0], W[1])), (0, top))
    k = int(blur_ratio * W[0] // 2 * 2) + 1
    return cv2.GaussianBlur(np.array(mm), (k, k), 0), [int(v) for v in crop_box]


def cmd_prep(a):
    from musetalk.utils.preprocessing import get_landmark_and_bbox, model as dw, inference_topdown, merge_data_samples
    from musetalk.utils.face_parsing import FaceParsing
    from musetalk.models.vae import VAE
    out = os.path.join(ROOT, "avatars", a.id); fdir = os.path.join(out, "frames")
    os.makedirs(fdir, exist_ok=True)
    for f in glob.glob(os.path.join(fdir, "*.png")): os.remove(f)
    def scaled(img):
        if a.scale == 1.0: return img
        return cv2.resize(img, (int(round(img.shape[1] * a.scale / 2) * 2), int(round(img.shape[0] * a.scale / 2) * 2)), interpolation=cv2.INTER_AREA)
    if a.video:
        tmp = os.path.join(out, "v25.mp4")
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", a.video, "-r", "25", "-an", "-c:v", "libx264", "-crf", "12", tmp], check=True)
        cap = cv2.VideoCapture(tmp); frames = []
        while True:
            ok, f = cap.read()
            if not ok or (a.max_frames and len(frames) >= a.max_frames): break
            frames.append(scaled(f))
    else:
        frames = [scaled(cv2.imread(a.img))]
    paths = []
    for i, f in enumerate(frames):
        p = os.path.join(fdir, f"{i:05d}.png"); cv2.imwrite(p, f); paths.append(p)
    coords, _ = get_landmark_and_bbox(paths, 0)
    bb = np.array([[int(v) for v in c] for c in coords], np.float32)
    if len(bb) > 1 and a.bbox_smooth > 1:  # temporal smoothing of the crop box -> less jitter of the generated patch
        k = np.ones(a.bbox_smooth) / a.bbox_smooth
        pad = np.pad(bb, ((a.bbox_smooth // 2, a.bbox_smooth // 2), (0, 0)), mode="edge")
        bb = np.stack([np.convolve(pad[:, j], k, "valid") for j in range(4)], 1)
    H = frames[0].shape[0]
    bboxes = [[int(round(x1)), int(round(y1)), int(round(x2)), min(int(round(y2)) + a.extra_margin, H)] for x1, y1, x2, y2 in bb]
    vae = VAE(model_path="./models/sd-vae", use_float16=False)
    fp = FaceParsing(left_cheek_width=a.cheek, right_cheek_width=a.cheek)
    lat, masks, crops, lms = [], [], [], []
    for f, (x1, y1, x2, y2) in zip(frames, bboxes):
        crop = cv2.resize(f[y1:y2, x1:x2], (256, 256), interpolation=cv2.INTER_LANCZOS4)
        lat.append(vae.get_latents_for_unet(crop).cpu())
        m, cb = blend_mask(fp, f, [x1, y1, x2, y2], a.parsing_mode, a.mask_blur, a.upper_ratio)
        masks.append(m); crops.append(cb)
        lms.append(merge_data_samples(inference_topdown(dw, f)).pred_instances.keypoints[0][23:91].astype(np.float32))
    np.save(os.path.join(out, "frames.npy"), np.stack(frames))
    cv2.imwrite(os.path.join(out, "mask0.png"), masks[0])
    x1, y1, x2, y2 = bboxes[0]
    meta = dict(vars(a), n_frames=len(frames), frame_size=[frames[0].shape[1], frames[0].shape[0]],
                face_px=[x2 - x1, y2 - y1], upscale_from_256=round(max(x2 - x1, y2 - y1) / 256, 3),
                bbox_jitter_px=float(np.abs(np.diff(np.array(bboxes), axis=0)).mean()) if len(bboxes) > 1 else 0.0)
    pickle.dump(dict(bboxes=bboxes, latents=torch.cat(lat), masks=masks, crop_boxes=crops, lm68=np.stack(lms)),
                open(os.path.join(out, "avatar.pkl"), "wb"))
    json.dump(meta, open(os.path.join(out, "meta.json"), "w"), indent=2)
    print(json.dumps(meta, indent=2))


def load_avatar(aid):
    d = os.path.join(ROOT, "avatars", aid)
    av = pickle.load(open(os.path.join(d, "avatar.pkl"), "rb"))
    av["frames"] = np.load(os.path.join(d, "frames.npy"))
    N = len(av["frames"])
    av["cycle"] = list(range(N)) + list(range(N - 2, 0, -1)) if N > 1 else [0]  # ping-pong loop
    return av


# ----------------------------------------------------------------------------- render
class TrtVae:
    def __init__(self, path, scale, max_batch):
        import tensorrt as trt
        self.rt = trt.Runtime(trt.Logger(trt.Logger.WARNING))
        self.engine = self.rt.deserialize_cuda_engine(open(path, "rb").read())
        self.ctx = self.engine.create_execution_context()
        self.stream = torch.cuda.Stream(); self.scale = scale; self.max_batch = max_batch

    def __call__(self, lat):
        outs = []
        self.stream.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(self.stream):
            for c in lat.split(self.max_batch, 0):
                s = (c / self.scale).float().contiguous()
                assert self.ctx.set_input_shape("latents", tuple(s.shape))
                o = torch.empty((s.shape[0], 3, 256, 256), device=DEV, dtype=torch.float32)
                self.ctx.set_tensor_address("latents", s.data_ptr()); self.ctx.set_tensor_address("image", o.data_ptr())
                if not self.ctx.execute_async_v3(self.stream.cuda_stream): raise RuntimeError("TRT VAE failed")
                outs.append(o)
            img = torch.cat(outs)
        torch.cuda.current_stream().wait_stream(self.stream)
        return img  # [-1, 1]


def to_uint8_bgr(img):  # convert on GPU, then a small uint8 D2H copy
    u8 = ((img / 2 + 0.5).clamp(0, 1) * 255).round().to(torch.uint8)
    return u8.permute(0, 2, 3, 1).flip(-1).contiguous().cpu().numpy()


def gate_weights(wav, n, hang=3, ramp=4, thr_db=12.0):
    """Per-frame weight of the generated face: 0 = show idle frame (mouth closed), 1 = generated.
    Speech = frame RMS > noise floor (10th pct) + thr_db, dilated by `hang` frames, linear ramp of `ramp` frames."""
    import soundfile as sf
    y, sr = sf.read(wav); y = y if y.ndim == 1 else y.mean(1)
    hop = sr / 25.0
    rms = np.array([np.sqrt(np.mean(y[int(i * hop):int((i + 1) * hop)] ** 2) + 1e-12) for i in range(n)])
    db = 20 * np.log10(rms); act = db > np.percentile(db, 10) + thr_db
    act = np.convolve(act.astype(float), np.ones(2 * hang + 1), "same") > 0
    w = np.convolve(act.astype(float), np.ones(ramp) / ramp, "same") if ramp > 1 else act.astype(float)
    return np.clip(w, 0, 1), act


def detail_map(face, lm_local, sigma, rx=0.78, ry=0.62, dy=0.22):
    """High-frequency detail of the source lower face, weighted to exclude the moving mouth zone
    (an ellipse of rx x ry mouth widths, centred dy mouth widths below the lips)."""
    face = face.astype(np.float32)
    detail = face - cv2.GaussianBlur(face, (0, 0), sigma)
    lips = lm_local[48:60]
    cx, cy = lips[:, 0].mean(), lips[:, 1].mean(); mw = lips[:, 0].max() - lips[:, 0].min()
    wmap = np.ones(face.shape[:2], np.float32)
    cv2.ellipse(wmap, (int(cx), int(cy + dy * mw)), (int(rx * mw), int(ry * mw)), 0, 0, 360, 0.0, -1)
    wmap = cv2.GaussianBlur(wmap, (0, 0), 0.12 * mw)
    return detail * wmap[..., None]


def post_face(rf, ori_face, mode):
    if "sharp" in mode:
        b = cv2.GaussianBlur(rf, (0, 0), 1.2); rf = cv2.addWeighted(rf, 1.6, b, -0.6, 0)
    if "color" in mode:  # match per-channel mean/std to the source face (upper half, unchanged region)
        h = rf.shape[0] // 2
        g, o = rf[:h].reshape(-1, 3).astype(np.float32), ori_face[:h].reshape(-1, 3).astype(np.float32)
        rf = np.clip((rf.astype(np.float32) - g.mean(0)) / (g.std(0) + 1e-6) * o.std(0) + o.mean(0), 0, 255).astype(np.uint8)
    return rf


def cmd_render(a):
    from musetalk.utils.audio_processor import AudioProcessor
    from musetalk.utils.blending_fast import get_image_blending_fast
    from musetalk.models.unet import PositionalEncoding, UNet
    from musetalk.models.vae import VAE
    from transformers import WhisperModel
    av = load_avatar(a.id)
    frames, bboxes, masks, crop_boxes, cycle = av["frames"], av["bboxes"], av["masks"], av["crop_boxes"], av["cycle"]
    H, W = frames[0].shape[:2]
    latents = av["latents"].to(DEV, torch.float16)
    out = a.out; os.makedirs(out, exist_ok=True)
    dets = None
    if a.detail > 0:
        dets = []
        for k, (x1, y1, x2, y2) in enumerate(bboxes):
            dets.append(np.round(detail_map(frames[k][y1:y2, x1:x2], av["lm68"][k] - np.array([x1, y1], np.float32), a.detail_sigma) * a.detail).astype(np.int16))

    vae = VAE(model_path="./models/sd-vae", use_float16=True); scale = vae.scaling_factor
    if a.unet == "trt":
        from musetalk.models.unet_tensorrt import TensorRTUNet
        unet = TensorRTUNet("models/tensorrt/unet_fp16.engine")
    else:
        unet = UNet(unet_config="models/musetalkV15/musetalk.json", model_path="models/musetalkV15/unet.pth", device=DEV).model.half().to(DEV)
    pe = PositionalEncoding(d_model=384).half().to(DEV)
    if a.vae == "trt":
        dec = TrtVae("models/tensorrt/vae_decoder_fp16.engine", scale, 16); vae.vae.decoder = None
    elif a.vae == "trt8":
        dec = TrtVae(os.path.join(ROOT, "engines/vae_decoder_fp16_opt8.engine"), scale, 8); vae.vae.decoder = None
    elif a.vae == "taesd":
        from diffusers import AutoencoderTiny
        tiny = AutoencoderTiny.from_pretrained(os.path.join(ROOT, "models/taesd"), torch_dtype=torch.float16).to(DEV).eval()
        dec = lambda lat: tiny.decode(lat.half()).sample  # TAESD decodes scaled SD latents directly, output [-1,1]
    else:
        dec = lambda lat: vae.vae.decode(lat / scale).sample
    ap = AudioProcessor(feature_extractor_path="./models/whisper")
    whisper = WhisperModel.from_pretrained("./models/whisper").to(DEV, torch.float16).eval()
    ts = torch.tensor([0], device=DEV)
    cyc_t = torch.as_tensor(cycle, device=DEV)

    def infer(it, sink, stats):
        for ids, wb in it:
            t = time.perf_counter()
            af = pe(wb.to(DEV))
            lb = latents[cyc_t[torch.as_tensor(ids, device=DEV) % len(cycle)]]
            pred = unet(lb, ts, encoder_hidden_states=af).sample if a.unet == "trt" else unet(lb, ts, encoder_hidden_states=af, return_dict=False)[0]
            if a.sync_stats: torch.cuda.synchronize(); stats["unet"].append(time.perf_counter() - t); t = time.perf_counter()
            img = dec(pred.half())
            if a.sync_stats: torch.cuda.synchronize(); stats["vae"].append(time.perf_counter() - t); t = time.perf_counter()
            rec = to_uint8_bgr(img)
            stats["gpu_wait_d2h"].append(time.perf_counter() - t)
            sink((ids, rec))

    def batches(chunks, gen_idx):
        for i in range(0, len(gen_idx), a.batch):
            ids = gen_idx[i:i + a.batch]; yield ids, chunks[torch.as_tensor(ids, device=chunks.device)]

    def run(audio, measure):
        stats = {k: [] for k in ["unet", "vae", "gpu_wait_d2h", "resize", "post", "blend", "encode", "dump"]}
        q = queue.Queue(maxsize=4); ready = []; enc = None; dump = None
        if measure:
            vcodec = ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency", "-crf", "18"] if a.encoder == "x264" else \
                     ["-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ll", "-rc", "vbr", "-cq", "19"]
            enc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", "25", "-i", "-",
                                    *vcodec, "-pix_fmt", "yuv420p", os.path.join(out, "video.mp4")], stdin=subprocess.PIPE)
        torch.cuda.synchronize(); t0 = time.time()
        feats, ll = ap.get_audio_feature(audio, weight_dtype=torch.float16)
        chunks = ap.get_whisper_chunk(feats, DEV, torch.float16, whisper, ll, fps=25, audio_padding_length_left=2, audio_padding_length_right=2)
        torch.cuda.synchronize(); t_wh = time.time() - t0
        n = len(chunks)
        w = gate_weights(audio, n, a.gate_hang, a.gate_ramp, a.gate_db)[0] if a.gate else np.ones(n)
        gen_idx = np.where(w > 0)[0].tolist()
        if measure and a.dump:  # fixed dump window = crop box of frame 0 (+ margin for head motion)
            xs, ys, xe, ye = crop_boxes[0]; m = 40
            DB = [max(0, xs - m), max(0, ys - m), min(W, xe + m), min(H, ye + m)]
            dump = np.lib.format.open_memmap(os.path.join(out, "crops.npy"), mode="w+", dtype=np.uint8, shape=(n, DB[3] - DB[1], DB[2] - DB[0], 3))
            json.dump(dict(dump_box=DB, cycle_len=len(cycle)), open(os.path.join(out, "dump.json"), "w"))

        def consumer():
            buf = {}
            for i in range(n):
                k = cycle[i % len(cycle)]; fr = frames[k]
                if w[i] > 0:
                    while i not in buf:
                        ids, rec = q.get(); buf.update(zip(ids, rec))
                    rf = buf.pop(i); x1, y1, x2, y2 = bboxes[k]
                    t = time.perf_counter()
                    rf2 = cv2.resize(rf, (x2 - x1, y2 - y1), interpolation=a.interp)
                    stats["resize"].append(time.perf_counter() - t); t = time.perf_counter()
                    if a.post != "none": rf2 = post_face(rf2, fr[y1:y2, x1:x2], a.post)
                    if dets is not None: rf2 = cv2.add(rf2, dets[k], dtype=cv2.CV_8U)
                    stats["post"].append(time.perf_counter() - t); t = time.perf_counter()
                    comb = get_image_blending_fast(fr.copy(), rf2, bboxes[k], masks[k], crop_boxes[k])
                    if w[i] < 1:
                        xs, ys, xe, ye = crop_boxes[k]
                        comb[ys:ye, xs:xe] = cv2.addWeighted(comb[ys:ye, xs:xe], float(w[i]), fr[ys:ye, xs:xe], float(1 - w[i]), 0)
                    stats["blend"].append(time.perf_counter() - t)
                else:
                    comb = fr
                if enc:
                    t = time.perf_counter(); enc.stdin.write(comb.tobytes()); stats["encode"].append(time.perf_counter() - t)
                if dump is not None:
                    t = time.perf_counter(); dump[i] = comb[DB[1]:DB[3], DB[0]:DB[2]]; stats["dump"].append(time.perf_counter() - t)
                ready.append(time.time() - t0)
        th = threading.Thread(target=consumer); th.start()
        infer(batches(chunks, gen_idx), q.put, stats); th.join()
        if enc: enc.stdin.close(); enc.wait()
        if dump is not None: dump.flush()
        return n, t_wh, ready, time.time() - t0, stats, len(gen_idx)

    run("data/audio/yongen.wav", False)  # warm-up
    smi = subprocess.Popen(["nvidia-smi", "--query-gpu=memory.used,utilization.gpu", "--format=csv,noheader,nounits", "-lms", "250", "-f", os.path.join(out, "nvsmi.csv")])
    import psutil; psutil.cpu_percent(None)
    n, t_wh, ready, wall, st, ngen = run(a.audio, True)
    cpu = psutil.cpu_percent(None); smi.terminate(); smi.wait()
    r = np.asarray(ready); dl = r[0] + np.arange(n) / 25.0
    pct = lambda v, p: round(float(np.percentile(np.asarray(v) * 1000, p)), 2) if v else None
    mem = np.asarray([[int(x) for x in l.split(",")] for l in open(os.path.join(out, "nvsmi.csv")) if l.strip()])
    S = dict(id=a.id, unet=a.unet, vae=a.vae, batch=a.batch, encoder=a.encoder, post=a.post, interp=a.interp, dump=a.dump,
             gate=a.gate, detail=a.detail, frame_size=[W, H], avatar_frames=len(frames), gen_frames=ngen,
             frames=n, wall_s=round(wall, 2), fps=round(n / wall, 2), gen_fps=round(ngen / wall, 2), whisper_ms=round(t_wh * 1000, 1),
             first_frame_ms=round(r[0] * 1000, 1), late_frames=int((r > dl + 1e-3).sum()), max_lag_ms=round(float(max(0, (r - dl).max()) * 1000), 1),
             cpu_pct_system=cpu, vram_mib_max=int(mem[:, 0].max()), gpu_util_mean=round(float(mem[:, 1].mean()), 1),
             stages={k: dict(ms_per_frame=round(sum(v) / n * 1000, 2), p50=pct(v, 50), p95=pct(v, 95)) for k, v in st.items() if v})
    json.dump(S, open(os.path.join(out, "summary.json"), "w"), indent=2)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", os.path.join(out, "video.mp4"), "-i", a.audio, "-c:v", "copy", "-c:a", "aac", "-shortest", os.path.join(out, "with_audio.mp4")])
    print(json.dumps(S, indent=2))


if __name__ == "__main__":
    ap_ = argparse.ArgumentParser(); sp = ap_.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("prep")
    p.add_argument("--img"); p.add_argument("--video"); p.add_argument("--id", required=True); p.add_argument("--max_frames", type=int, default=0)
    p.add_argument("--scale", type=float, default=1.0); p.add_argument("--extra_margin", type=int, default=10)
    p.add_argument("--parsing_mode", default="jaw"); p.add_argument("--cheek", type=int, default=90)
    p.add_argument("--mask_blur", type=float, default=0.1); p.add_argument("--upper_ratio", type=float, default=0.5)
    p.add_argument("--bbox_smooth", type=int, default=5)
    r = sp.add_parser("render")
    r.add_argument("--id", required=True); r.add_argument("--audio", required=True); r.add_argument("--out", required=True)
    r.add_argument("--unet", default="trt", choices=["trt", "pt"]); r.add_argument("--vae", default="trt", choices=["trt", "trt8", "taesd", "pt"])
    r.add_argument("--batch", type=int, default=8); r.add_argument("--encoder", default="x264", choices=["x264", "nvenc"])
    r.add_argument("--post", default="none"); r.add_argument("--interp", type=int, default=cv2.INTER_LINEAR)
    r.add_argument("--dump", action="store_true"); r.add_argument("--sync_stats", action="store_true")
    r.add_argument("--gate", action="store_true"); r.add_argument("--gate_db", type=float, default=12.0)
    r.add_argument("--gate_hang", type=int, default=1); r.add_argument("--gate_ramp", type=int, default=4)
    r.add_argument("--detail", type=float, default=0.0); r.add_argument("--detail_sigma", type=float, default=2.0)
    a = ap_.parse_args()
    cmd_prep(a) if a.cmd == "prep" else cmd_render(a)

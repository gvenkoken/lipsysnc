"""MuseTalk live avatar service.

WebSocket /ws?sr=24000
  client -> server  binary : PCM16 LE mono audio at `sr` (appended to the open utterance)
                    text   : {"type":"flush"}      end of the current utterance (e.g. one TTS sentence)
                             {"type":"interrupt"}  drop queued speech, return to idle
  server -> client  text   : {"type":"init", mime, width, height, fps, sample_rate}
                             {"type":"utterance", id, state: started|ended, stream_t, latency_ms}
                             {"type":"stats", ...} every 2 s, {"type":"error", code, message}
                    binary : fragmented MP4 (first message = init segment, then moof+mdat fragments)

The output stream never stops: idle frames (ping-pong loop of the base video) when nobody speaks,
generated mouth frames with the utterance audio muxed in when speaking. One session per GPU.
Run via run_live.sh (cwd ~/avatar-service/MuseTalk). Writes only under ~/audit.
"""
import argparse, asyncio, collections, json, os, subprocess, sys, tempfile, threading, time

import numpy as np, cv2, torch

sys.path.insert(0, os.getcwd())
sys.path.insert(0, os.path.expanduser("~/audit"))
from avatar_lab import DEV, ROOT, TrtVae, detail_map, load_avatar, post_face, to_uint8_bgr  # noqa: E402

FPS = 25
S16 = 16000 // FPS          # 640 whisper-rate samples per video frame
LOOKAHEAD = 3               # frames of future audio a frame needs (whisper window + gate ramp)


# ----------------------------------------------------------------------------- model engine
class Engine:
    def __init__(self, a):
        from musetalk.models.unet import PositionalEncoding
        from musetalk.models.unet_tensorrt import TensorRTUNet
        from musetalk.models.vae import VAE
        from musetalk.utils.blending_fast import get_image_blending_fast
        from transformers import AutoFeatureExtractor, WhisperModel
        self.a = a
        av = load_avatar(a.avatar)
        self.frames, self.bboxes, self.masks, self.crop_boxes, self.cycle = av["frames"], av["bboxes"], av["masks"], av["crop_boxes"], av["cycle"]
        self.L = len(self.cycle)
        self.H, self.W = self.frames[0].shape[:2]
        self.latents = av["latents"].to(DEV, torch.float16)
        self.lm68 = av["lm68"]
        self.dets = []
        if a.detail > 0:
            for k, (x1, y1, x2, y2) in enumerate(self.bboxes):
                d = detail_map(self.frames[k][y1:y2, x1:x2], av["lm68"][k] - np.array([x1, y1], np.float32), a.detail_sigma, a.detail_rx, a.detail_ry, a.detail_dy)
                self.dets.append(np.round(d * a.detail).astype(np.int16))
        vae = VAE(model_path="./models/sd-vae", use_float16=True)
        self.dec = TrtVae(os.path.join(ROOT, "engines/vae_decoder_fp16_opt8.engine"), vae.scaling_factor, 8)
        del vae
        self.unet = TensorRTUNet("models/tensorrt/unet_fp16.engine")
        self.pe = PositionalEncoding(d_model=384).half().to(DEV)
        self.fe = AutoFeatureExtractor.from_pretrained("./models/whisper")
        self.whisper = WhisperModel.from_pretrained("./models/whisper").to(DEV, torch.float16).eval()
        self.ts = torch.tensor([0], device=DEV)
        self.blend = get_image_blending_fast
        if a.tone > 0:
            self.match_tone(a)
        torch.cuda.empty_cache()

    def face_at(self, face, k):
        """256 px generated face -> size of the face box of base frame k, sharpened."""
        x1, y1, x2, y2 = self.bboxes[k]
        return post_face(cv2.resize(face, (x2 - x1, y2 - y1), interpolation=cv2.INTER_CUBIC), None, "sharp")

    def match_tone(self, a):
        """Keep the generated face in the skin tone of the base video.

        The model draws the lower face a little darker and redder than the source. Shown next to the untouched
        base frames (every pause in the speech) that reads as the skin around the mouth changing colour. For each
        base frame the face the model draws for silence is compared with the source face; the low-frequency part
        of the difference is folded into the per-frame detail map, so it costs nothing while streaming.
        The difference is learned from skin only and carried across the lips: taken from the lips themselves it
        would tint the teeth whenever the mouth opens."""
        N = len(self.frames); path = os.path.join(ROOT, "avatars", a.avatar, f"tone2_s{a.tone_sigma:g}.npy")
        if os.path.exists(path):
            tone = np.load(path)
        else:
            pr = self.prompts(self.whisper_feats(np.zeros(2 * 16000, np.float32)), [25])
            tone = []
            for s in range(0, N, 8):
                ks = list(range(s, min(N, s + 8)))
                for k, face in zip(ks, self.generate(pr.expand(len(ks), -1, -1), ks)):
                    x1, y1, x2, y2 = self.bboxes[k]
                    d = self.frames[k][y1:y2, x1:x2].astype(np.float32) - self.face_at(face, k).astype(np.float32)
                    d = cv2.resize(d, (64, 64), interpolation=cv2.INTER_AREA)       # boxes differ by a pixel or two
                    lips = self.lm68[k][48:60] - np.array([x1, y1], np.float32); mw = lips[:, 0].max() - lips[:, 0].min()
                    fx, fy = 64 / (x2 - x1), 64 / (y2 - y1); skin = np.ones((64, 64), np.float32)
                    cv2.ellipse(skin, (int(round(lips[:, 0].mean() * fx)), int(round((lips[:, 1].mean() + 0.03 * mw) * fy))),
                                (int(round(0.62 * mw * fx)), int(round(0.26 * mw * fy))), 0, 0, 360, 0.0, -1)
                    fine, wide = a.tone_sigma * 64, max(4 * a.tone_sigma, 0.1) * 64
                    near = cv2.GaussianBlur(skin, (0, 0), fine); far = cv2.GaussianBlur(skin, (0, 0), wide)
                    t1 = cv2.GaussianBlur(d * skin[..., None], (0, 0), fine) / np.maximum(near, 1e-3)[..., None]
                    t2 = cv2.GaussianBlur(d * skin[..., None], (0, 0), wide) / np.maximum(far, 1e-3)[..., None]
                    tone.append(near[..., None] * t1 + (1 - near[..., None]) * t2)
            tone = np.stack(tone)
            if N > 4:                                                               # no flicker from frame to frame
                pad = np.pad(tone, ((2, 2), (0, 0), (0, 0), (0, 0)), mode="edge")
                tone = sum(pad[i:i + N] for i in range(5)) / 5
            tone = tone.astype(np.float16)
            try: np.save(path, tone)
            except OSError: pass
        self.tone_abs = float(np.abs(tone.astype(np.float32)).mean())
        for k, (x1, y1, x2, y2) in enumerate(self.bboxes):
            t = np.round(cv2.resize(tone[k].astype(np.float32), (x2 - x1, y2 - y1), interpolation=cv2.INTER_CUBIC) * a.tone).astype(np.int16)
            if k < len(self.dets): self.dets[k] += t
            else: self.dets.append(t)

    def whisper_feats(self, y16):
        """Encoder hidden states at 50 Hz for <= 30 s of 16 kHz audio: (n50, 5, 384) on GPU."""
        f = self.fe(y16, return_tensors="pt", sampling_rate=16000).input_features.to(DEV, torch.float16)
        hs = torch.stack(self.whisper.encoder(f, output_hidden_states=True).hidden_states, dim=2)[0]
        return hs[: int(len(y16) / 16000 * 50)]

    @staticmethod
    def prompts(feats, rel_ids):
        """Same windows as AudioProcessor.get_whisper_chunk (2 frames left/right): feats[2f-4 : 2f+6]."""
        z = feats.new_zeros((4, 5, 384))
        pad = torch.cat([z, feats, z, z, z])
        return torch.stack([pad[2 * f: 2 * f + 10].reshape(50, 384) for f in rel_ids])

    def generate(self, prompts, base_pos):
        """prompts (B,50,384) + base positions -> generated 256x256 BGR faces (B,256,256,3) uint8."""
        af = self.pe(prompts)
        idx = torch.as_tensor([self.cycle[p % self.L] for p in base_pos], device=DEV)
        pred = self.unet(self.latents[idx], self.ts, encoder_hidden_states=af).sample
        return to_uint8_bgr(self.dec(pred.half()))

    def compose(self, face, pos, w):
        k = self.cycle[pos % self.L]; fr = self.frames[k]
        if face is None or w <= 0:
            return fr
        rf = self.face_at(face, k)
        if self.dets:
            rf = cv2.add(rf, self.dets[k], dtype=cv2.CV_8U)
        comb = self.blend(fr.copy(), rf, self.bboxes[k], self.masks[k], self.crop_boxes[k])
        if w < 1:
            xs, ys, xe, ye = self.crop_boxes[k]
            comb[ys:ye, xs:xe] = cv2.addWeighted(comb[ys:ye, xs:xe], float(w), fr[ys:ye, xs:xe], float(1 - w), 0)
        return comb


# ----------------------------------------------------------------------------- utterance
class Utterance:
    def __init__(self, uid, sr):
        import soxr
        self.id, self.sr, self.spf = uid, sr, sr // FPS
        self.play = np.zeros(0, np.int16)       # audio at client rate, muxed into the stream
        self.y16 = np.zeros(0, np.float32)      # 16 kHz copy for whisper and the gate
        self.rs = soxr.ResampleStream(sr, 16000, 1, dtype="float32") if sr != 16000 else None
        self.flushed = False
        self.P0 = None                          # base-loop position of frame 0
        self.next_gen = 0; self.emitted = 0
        self.ready = {}                         # frame index -> composed BGR frame
        self.cache = None                       # (len16, feats)
        self.cancelled = False
        self.t_first = time.perf_counter(); self.t_flush = None
        self.lock = threading.Lock()

    def add(self, pcm):
        x = pcm.astype(np.float32) / 32768.0
        y = self.rs.resample_chunk(x) if self.rs else x
        with self.lock:
            self.play = np.concatenate([self.play, pcm]); self.y16 = np.concatenate([self.y16, y.astype(np.float32)])

    def flush(self):
        with self.lock:
            if self.rs:
                self.y16 = np.concatenate([self.y16, self.rs.resample_chunk(np.zeros(0, np.float32), last=True).astype(np.float32)])
            self.flushed = True; self.t_flush = time.perf_counter()

    def total(self):
        return int(np.ceil(len(self.y16) / S16)) if self.flushed else None

    def available(self):
        return self.total() if self.flushed else max(0, len(self.y16) // S16 - LOOKAHEAD)

    def play_slice(self, i):
        s = self.play[i * self.spf:(i + 1) * self.spf]
        return s if len(s) == self.spf else np.pad(s, (0, self.spf - len(s)))

    def gate(self, ids, a):
        """Weight of the generated mouth per frame (0 = keep the closed-mouth base frame)."""
        y = self.y16; n = int(np.ceil(len(y) / S16))
        if n == 0:
            return np.zeros(len(ids))
        yp = np.pad(y, (0, n * S16 - len(y)))
        db = 20 * np.log10(np.sqrt((yp.reshape(n, S16) ** 2).mean(1)) + 1e-9)
        thr = max(a.gate_floor_db, db.max() - a.gate_range_db)
        act = (db > thr).astype(float)
        act = np.convolve(act, np.ones(2 * a.gate_hang + 1), "same") > 0
        w = np.convolve(act.astype(float), np.ones(a.gate_ramp) / a.gate_ramp, "same")
        return np.clip(np.array([w[i] if i < n else 0.0 for i in ids]), 0, 1)


# ----------------------------------------------------------------------------- session
class Session:
    def __init__(self, eng, sr, loop, outq, a):
        self.e, self.sr, self.loop, self.outq, self.a = eng, sr, loop, outq, a
        self.spf = sr // FPS
        self.silence = np.zeros(self.spf, np.int16).tobytes()
        self.utts = collections.deque(); self.open = None; self.uid = 0
        self.lock = threading.Lock(); self.wake = threading.Event()
        self.c = 0                              # base-loop position of the next emitted frame
        self.alive = True
        self.blendq = __import__("queue").Queue(maxsize=8)
        self.st = dict(gen_frames=0, gpu_s=0.0, whisper_s=0.0, emitted=0, underruns=0, clock_resets=0, t0=time.perf_counter())
        self.tmp = tempfile.mkdtemp(prefix="sess_", dir=os.path.join(ROOT, "live"))
        self.fifo = os.path.join(self.tmp, "audio.fifo"); os.mkfifo(self.fifo)
        vf = ["-vf", f"scale=-2:{a.out_h}"] if a.out_h else []
        self.ff = subprocess.Popen(
            ["ffmpeg", "-nostdin", "-v", "error",
             "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{eng.W}x{eng.H}", "-r", str(FPS), "-probesize", "32", "-analyzeduration", "0", "-thread_queue_size", "64", "-i", "pipe:0",
             "-f", "s16le", "-ar", str(sr), "-ac", "1", "-probesize", "32", "-analyzeduration", "0", "-thread_queue_size", "512", "-i", self.fifo,
             "-map", "0:v", "-map", "1:a", *vf,
             "-c:v", "h264_nvenc", "-preset", "p1", "-tune", "ll", "-zerolatency", "1", "-bf", "0", "-g", str(2 * FPS),
             "-rc", "cbr", "-b:v", a.bitrate, "-pix_fmt", "yuv420p",
             "-c:a", "aac", "-b:a", "96k",
             "-f", "mp4", "-movflags", "frag_keyframe+empty_moov+default_base_moof", "-frag_duration", str(a.frag_ms * 1000), "pipe:1"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self.gpu_loop, self.blend_loop, self.emit_loop, self.read_loop, self.stats_loop)]
        for t in self.threads: t.start()

    # -- messaging (thread-safe, ordered through one asyncio queue)
    def send(self, item):
        self.loop.call_soon_threadsafe(self.outq.put_nowait, item)

    def event(self, **kw):
        self.send(json.dumps(kw))

    # -- client input
    def audio(self, pcm):
        with self.lock:
            if self.open is None:
                self.uid += 1; self.open = Utterance(self.uid, self.sr); self.utts.append(self.open)
            u = self.open
        u.add(pcm); self.wake.set()

    def flush(self):
        with self.lock:
            u, self.open = self.open, None
        if u: u.flush(); self.wake.set()

    def interrupt(self):
        with self.lock:
            for u in self.utts: u.cancelled = True
            dropped = [u.id for u in self.utts if u.emitted > 0 or u.P0 is not None]
            self.utts.clear(); self.open = None
        for uid in dropped: self.event(type="utterance", id=uid, state="ended", interrupted=True, stream_t=round(self.c / FPS, 3))
        self.wake.set()

    # -- GPU: whisper + UNet + VAE, in order, a little ahead of the playhead
    def gpu_loop(self):
        torch.set_grad_enabled(False)  # grad mode is per thread
        a = self.a
        while self.alive:
            with self.lock:
                u = next((x for x in self.utts if not x.cancelled and not (x.flushed and x.next_gen >= x.total())), None)
                prev_end = None
                if u is not None:
                    i = self.utts.index(u)
                    if i > 0 and not self.utts[i - 1].flushed: u = None  # earlier one still streaming
                    elif i > 0: p = self.utts[i - 1]; prev_end = (p.P0 or self.c) + p.total()
            if u is None:
                self.wake.wait(0.05); self.wake.clear(); continue
            with u.lock:
                avail, flushed, n16 = u.available(), u.flushed, len(u.y16)
            todo = avail - u.next_gen
            want = a.first_batch if u.next_gen == 0 else a.batch
            if todo <= 0 or (not flushed and todo < min(want, 4)) or (u.P0 is not None and u.next_gen - u.emitted > a.max_ahead):
                self.wake.wait(0.01); self.wake.clear(); continue
            n = min(want, todo)
            with self.lock:
                if u.cancelled: continue
                if u.P0 is None:
                    u.P0 = max(self.c + (a.lead_flushed if flushed else a.lead_stream), prev_end or 0)
            ids = list(range(u.next_gen, u.next_gen + n))
            with u.lock:
                w = u.gate(ids, a)
            gen = [i for i, wi in zip(ids, w) if wi > 0]
            faces = {}
            if gen:
                t = time.perf_counter()
                # whisper window: whole utterance while <= 28 s, else the last 28 s before the batch end
                end16 = min(n16, (gen[-1] + LOOKAHEAD + 1) * S16) if flushed else n16
                ws = max(0, (end16 - 28 * 16000) // S16) * S16
                if u.cache is None or u.cache[0] != (ws, n16):
                    with u.lock:
                        y = u.y16[ws:n16]
                    feats = self.e.whisper_feats(y); torch.cuda.synchronize()
                    u.cache = ((ws, n16), feats)
                    self.st["whisper_s"] += time.perf_counter() - t
                feats = u.cache[1]
                pr = self.e.prompts(feats, [i - ws // S16 for i in gen])
                out = self.e.generate(pr, [u.P0 + i for i in gen])
                faces = dict(zip(gen, out))
                self.st["gpu_s"] += time.perf_counter() - t; self.st["gen_frames"] += len(gen)
            u.next_gen += n
            self.blendq.put((u, ids, w, faces))

    # -- CPU: paste the generated mouth into the base frame
    def blend_loop(self):
        while self.alive:
            try:
                u, ids, w, faces = self.blendq.get(timeout=0.1)
            except Exception:
                continue
            if u.cancelled: continue
            for i, wi in zip(ids, w):
                u.ready[i] = self.e.compose(faces.get(i), u.P0 + i, wi)

    # -- real-time clock: exactly one frame + one frame of audio every 40 ms
    def emit_loop(self):
        # O_RDWR: opening never blocks (ffmpeg reads video stdin first, then opens the fifo)
        afd = os.fdopen(os.open(self.fifo, os.O_RDWR), "wb", buffering=0)
        period = 1.0 / FPS; t_next = time.perf_counter(); last = self.e.frames[self.e.cycle[0]]
        held = bytes(2 * int(self.sr * self.a.audio_delay_ms / 1000))   # audio lags the picture by this much (lips lead the sound)
        try:
            while self.alive:
                now = time.perf_counter()
                if now < t_next: time.sleep(t_next - now)
                elif now - t_next > 0.25: t_next = now; self.st["clock_resets"] += 1
                t_next += period
                ev = []
                with self.lock:
                    u = self.utts[0] if self.utts and self.utts[0].P0 is not None else None
                    if u is not None and u.flushed and u.total() == 0:
                        self.utts.popleft(); u = None
                    if u is not None and self.c >= u.P0 + u.emitted:
                        i = u.emitted
                        if i in u.ready:
                            frame = u.ready.pop(i); aud = u.play_slice(i).tobytes()
                            if i == 0:
                                ref = u.t_flush if (u.t_flush and u.t_flush - u.t_first < 0.05) else u.t_first
                                ev.append(dict(type="utterance", id=u.id, state="started", stream_t=round(self.c / FPS, 3),
                                               latency_ms=round((time.perf_counter() - ref) * 1000, 1)))
                            u.emitted += 1; self.c += 1
                            if u.flushed and u.emitted >= u.total():
                                self.utts.popleft()
                                ev.append(dict(type="utterance", id=u.id, state="ended", stream_t=round(self.c / FPS, 3)))
                        else:
                            frame, aud = last, self.silence; self.st["underruns"] += 1
                    else:
                        frame = self.e.frames[self.e.cycle[self.c % self.e.L]]; aud = self.silence; self.c += 1
                for x in ev: self.event(**x)
                if held: held += aud; aud, held = held[:2 * self.spf], held[2 * self.spf:]
                self.ff.stdin.write(frame.tobytes()); afd.write(aud)
                last = frame; self.st["emitted"] += 1
        except (BrokenPipeError, ValueError, OSError):
            pass
        finally:
            try: afd.close()
            except Exception: pass

    # -- ffmpeg stdout -> top-level MP4 boxes -> init segment, then moof+mdat fragments
    def read_loop(self):
        buf = b""; init = b""; frag = b""; sent_init = False
        while True:
            chunk = self.ff.stdout.read1(1 << 16) if hasattr(self.ff.stdout, "read1") else self.ff.stdout.read(1 << 16)
            if not chunk: break
            buf += chunk
            while len(buf) >= 8:
                size = int.from_bytes(buf[:4], "big"); typ = buf[4:8]
                if size < 8 or len(buf) < size: break
                box, buf = buf[:size], buf[size:]
                if not sent_init:
                    init += box
                    if typ == b"moov":
                        self.event(type="init", mime=mime_of(init), width=self.e.W, height=self.e.H, fps=FPS, sample_rate=self.sr)
                        self.send(init); sent_init = True
                elif typ == b"moof":
                    frag = box
                elif typ == b"mdat":
                    self.send(frag + box); frag = b""

    def stats_loop(self):
        last = dict(self.st); tl = time.perf_counter()
        while self.alive:
            time.sleep(2.0)
            now = time.perf_counter(); dt = now - tl; s = dict(self.st)
            g = s["gen_frames"] - last["gen_frames"]
            self.event(type="stats", out_fps=round((s["emitted"] - last["emitted"]) / dt, 1),
                       gen_fps_busy=round(g / max(1e-6, s["gpu_s"] - last["gpu_s"]), 1) if g else None,
                       whisper_ms=round((s["whisper_s"] - last["whisper_s"]) * 1000, 1),
                       underruns=s["underruns"], clock_resets=s["clock_resets"], queued=len(self.utts),
                       vram_mib=int(torch.cuda.memory_reserved() / 2 ** 20))
            last, tl = s, now

    def close(self):
        self.alive = False
        with self.lock:
            for u in self.utts: u.cancelled = True
        for f in (self.ff.stdin.close,):
            try: f()
            except Exception: pass
        try: self.ff.wait(timeout=3)
        except Exception: self.ff.kill()
        try: os.remove(self.fifo); os.rmdir(self.tmp)
        except Exception: pass


def mime_of(init):
    i = init.find(b"avcC")
    prof = init[i + 5:i + 8].hex().upper() if i >= 0 else "42E01F"
    return f'video/mp4; codecs="avc1.{prof}, mp4a.40.2"'


# ----------------------------------------------------------------------------- web app
def build_app(eng, a):
    from fastapi import FastAPI, WebSocket, WebSocketDisconnect
    from fastapi.responses import FileResponse, JSONResponse
    from fastapi.staticfiles import StaticFiles
    app = FastAPI()
    busy = threading.Lock()

    @app.get("/health")
    def health():
        return JSONResponse(dict(ok=True, busy=busy.locked(), avatar=a.avatar, width=eng.W, height=eng.H, fps=FPS))

    @app.get("/sample.wav")
    def sample():
        return FileResponse(a.sample)

    @app.websocket("/ws")
    async def ws(sock: WebSocket):
        await sock.accept()
        if not busy.acquire(blocking=False):
            await sock.send_text(json.dumps(dict(type="error", code="busy", message="Bu GPU'da zaten bir oturum açık.")))
            await sock.close(code=1013); return
        sr = int(sock.query_params.get("sr", "24000"))
        if sr % FPS or not 8000 <= sr <= 48000:
            busy.release()
            await sock.send_text(json.dumps(dict(type="error", code="sample_rate", message="sr 25'e bölünebilmeli (16000/24000/48000).")))
            await sock.close(code=1003); return
        outq = asyncio.Queue()
        sess = Session(eng, sr, asyncio.get_running_loop(), outq, a)

        async def sender():
            while True:
                item = await outq.get()
                if item is None: return
                await (sock.send_text(item) if isinstance(item, str) else sock.send_bytes(item))

        st = asyncio.create_task(sender())
        try:
            while True:
                m = await sock.receive()
                if m["type"] == "websocket.disconnect": break
                if m.get("bytes"):
                    b = m["bytes"]; sess.audio(np.frombuffer(b[: len(b) // 2 * 2], np.int16))
                elif m.get("text"):
                    msg = json.loads(m["text"]); t = msg.get("type")
                    if t == "flush": sess.flush()
                    elif t == "interrupt": sess.interrupt()
                    elif t == "ping": await outq.put(json.dumps(dict(type="pong", t=msg.get("t"))))
        except WebSocketDisconnect:
            pass
        finally:
            sess.close(); await outq.put(None)
            try: await asyncio.wait_for(st, 2)
            except Exception: st.cancel()
            busy.release()

    app.mount("/", StaticFiles(directory=a.web, html=True), name="web")
    return app


def warmup(eng, a):
    import soundfile as sf
    y, sr = sf.read("data/audio/yongen.wav", dtype="float32")
    y = (y if y.ndim == 1 else y.mean(1))[: sr * 2]
    if sr != 16000:
        import soxr; y = soxr.resample(y, sr, 16000)
    for _ in range(2):
        f = eng.whisper_feats(y)
        for b in (a.first_batch, a.batch):
            out = eng.generate(eng.prompts(f, list(range(b))), list(range(b)))
            eng.compose(out[0], 0, 1.0)
    torch.cuda.synchronize()


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--avatar", default="man_P11")
    p.add_argument("--host", default="127.0.0.1"); p.add_argument("--port", type=int, default=8765)
    p.add_argument("--web", default=os.path.join(ROOT, "live/web")); p.add_argument("--sample", default=os.path.join(ROOT, "live/web/sample_tr.wav"))
    p.add_argument("--batch", type=int, default=8); p.add_argument("--first_batch", type=int, default=4)
    p.add_argument("--lead_flushed", type=int, default=8, help="frames reserved before a complete utterance starts")
    p.add_argument("--lead_stream", type=int, default=8, help="frames reserved before a streamed (mic) utterance starts")
    p.add_argument("--max_ahead", type=int, default=50, help="max generated-but-not-shown frames (memory bound)")
    p.add_argument("--detail", type=float, default=1.0); p.add_argument("--detail_sigma", type=float, default=4.0)
    p.add_argument("--detail_rx", type=float, default=0.85); p.add_argument("--detail_ry", type=float, default=0.42)
    p.add_argument("--detail_dy", type=float, default=0.10, help="zone around the mouth that gets no source detail, in mouth widths")
    p.add_argument("--tone", type=float, default=1.0, help="keep the generated face in the skin tone of the base video (0 = off)")
    p.add_argument("--tone_sigma", type=float, default=0.02, help="smoothness of the tone correction, as a share of the face box")
    p.add_argument("--gate_floor_db", type=float, default=-50.0); p.add_argument("--gate_range_db", type=float, default=30.0)
    p.add_argument("--gate_hang", type=int, default=1); p.add_argument("--gate_ramp", type=int, default=4)
    p.add_argument("--bitrate", default="3M"); p.add_argument("--out_h", type=int, default=960, help="scale output height (0 = native); 960 keeps the 256 px generated mouth close to its native size")
    p.add_argument("--frag_ms", type=int, default=80)
    p.add_argument("--audio_delay_ms", type=int, default=40, help="delay the audio track so the mouth does not trail the sound")
    return p.parse_args(argv)


if __name__ == "__main__":
    a = parse_args()
    t = time.time(); eng = Engine(a); warmup(eng, a)
    print(json.dumps(dict(ready=True, avatar=a.avatar, size=[eng.W, eng.H], loop_frames=eng.L, load_s=round(time.time() - t, 1),
                          vram_mib=int(torch.cuda.memory_reserved() / 2 ** 20))), flush=True)
    import uvicorn
    uvicorn.run(build_app(eng, a), host=a.host, port=a.port, log_level="warning", ws_max_size=8 * 2 ** 20)

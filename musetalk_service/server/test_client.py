"""Headless check of the live service: connect, send utterances like a TTS client, record the stream.
usage: python test_client.py out.mp4 [--url ws://127.0.0.1:8765/ws] [--wav sample] [--interrupt]"""
import argparse, json, threading, time
import numpy as np, soundfile as sf
from websockets.sync.client import connect

p = argparse.ArgumentParser(); p.add_argument("out"); p.add_argument("--url", default="ws://127.0.0.1:8765/ws")
p.add_argument("--wav", default="/home/azureuser/audit/live/web/sample_tr.wav"); p.add_argument("--sr", type=int, default=24000)
p.add_argument("--interrupt", action="store_true"); p.add_argument("--stream", action="store_true", help="send in real time, 20 ms chunks (mic-like)")
a = p.parse_args()

y, sr = sf.read(a.wav, dtype="int16"); assert sr == a.sr, sr
sentences = [y[: sr * 4], y[sr * 4: sr * 8], y[sr * 8:]]   # three "TTS sentences"
events, chunks = [], []
t0 = time.perf_counter()
with connect(f"{a.url}?sr={a.sr}", max_size=None) as ws:
    stop = False
    def rx():
        while not stop:
            try: m = ws.recv(timeout=0.5)
            except TimeoutError: continue
            except Exception: return
            if isinstance(m, str):
                d = json.loads(m); d["t"] = round(time.perf_counter() - t0, 3); events.append(d)
            else: chunks.append(m)
    th = threading.Thread(target=rx, daemon=True); th.start()
    time.sleep(2.0)                                           # idle stream
    sent = {}
    for k, s in enumerate(sentences, 1):
        sent[k] = time.perf_counter() - t0
        if a.stream:
            for i in range(0, len(s), sr // 50): ws.send(s[i:i + sr // 50].tobytes()); time.sleep(0.02)
        else:
            ws.send(s.tobytes())
        ws.send(json.dumps({"type": "flush"}))
        if a.interrupt and k == 2: time.sleep(1.5); ws.send(json.dumps({"type": "interrupt"})); break
        if not a.stream: time.sleep(0.3)                     # next sentence arrives while the first plays
    time.sleep(len(y) / sr + 3.0 if not a.interrupt else 4.0)
    stop = True; th.join(2)
open(a.out, "wb").write(b"".join(chunks))
st = [e for e in events if e["type"] == "stats"]
print(json.dumps(dict(init=[e for e in events if e["type"] == "init"],
                      utterances=[e for e in events if e["type"] == "utterance"], sent_at=sent,
                      stats_last=st[-1] if st else None, stats_speaking=[e for e in st if e.get("gen_fps_busy")],
                      bytes=sum(map(len, chunks)), wall=round(time.perf_counter() - t0, 1)), indent=1))

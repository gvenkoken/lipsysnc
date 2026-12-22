// MuseTalk live avatar client: no dependencies, ES module.
//
//   import { MuseTalkLive } from './musetalk-live.js';
//   const avatar = new MuseTalkLive({ url: 'ws://127.0.0.1:8765/ws', video: document.querySelector('video') });
//   await avatar.connect();                 // idle avatar starts streaming (call from a click: autoplay with sound)
//   avatar.sendPcm16(int16Chunk);           // PCM16 mono at avatar.sampleRate (default 24 kHz = OpenAI TTS "pcm")
//   avatar.flush();                         // end of one utterance (e.g. one TTS sentence)
//   avatar.interrupt();                     // barge-in: drop queued speech, back to idle
//   await avatar.speakBlob(fileOrBlob);     // any audio file the browser can decode
//   await avatar.startMic(); avatar.stopMic();
//   avatar.addEventListener('utterance' | 'shown' | 'stats' | 'state' | 'error', e => e.detail);
//   avatar.close();
//
// The audio of the reply is muxed into the video stream: do not play the TTS audio separately.

const MIC_WORKLET = `
class Tap extends AudioWorkletProcessor {
  process(inputs) { const c = inputs[0][0]; if (c) this.port.postMessage(c.slice(0)); return true; }
}
registerProcessor('musetalk-tap', Tap);`;

export function floatToPcm16(f32) {
  const out = new Int16Array(f32.length);
  for (let i = 0; i < f32.length; i++) { const v = Math.max(-1, Math.min(1, f32[i])); out[i] = v < 0 ? v * 0x8000 : v * 0x7fff; }
  return out;
}

export class MuseTalkLive extends EventTarget {
  constructor({ url, video, sampleRate = 24000, targetLatency = 0.25, maxLatency = 0.8 }) {
    super();
    this.url = url; this.video = video; this.sampleRate = sampleRate;
    this.targetLatency = targetLatency; this.maxLatency = maxLatency;
    this.queue = []; this.pending = new Map(); this.state = 'idle';
  }

  emit(type, detail) { this.dispatchEvent(new CustomEvent(type, { detail })); }
  setState(state) { this.state = state; this.emit('state', state); }

  async connect() {
    if (this.ws) return;
    this.setState('connecting');
    this.media = new MediaSource();
    this.objectUrl = URL.createObjectURL(this.media);
    this.video.src = this.objectUrl;
    await new Promise(resolve => this.media.addEventListener('sourceopen', resolve, { once: true }));
    const sep = this.url.includes('?') ? '&' : '?';
    const ws = this.ws = new WebSocket(`${this.url}${sep}sr=${this.sampleRate}`);
    ws.binaryType = 'arraybuffer';
    await new Promise((resolve, reject) => {
      ws.onopen = resolve;
      ws.onerror = () => reject(new Error('MuseTalk servisine bağlanılamadı'));
    });
    ws.onmessage = e => typeof e.data === 'string' ? this.onJson(JSON.parse(e.data)) : this.append(new Uint8Array(e.data));
    ws.onclose = () => { if (this.ws === ws) { this.cleanup(); this.setState('closed'); } };
    this.timer = setInterval(() => this.keepLive(), 200);
  }

  onJson(msg) {
    if (msg.type === 'init') {
      if (!MediaSource.isTypeSupported(msg.mime)) { this.emit('error', { code: 'codec', message: `Tarayıcı desteklemiyor: ${msg.mime}` }); return; }
      this.buffer = this.media.addSourceBuffer(msg.mime);
      this.buffer.mode = 'segments';
      this.buffer.addEventListener('updateend', () => this.pump());
      this.info = msg; this.setState('live');
      this.video.play().catch(() => this.emit('error', { code: 'autoplay', message: 'Oynatma için sayfaya tıklayın' }));
    } else if (msg.type === 'utterance') {
      if (msg.state === 'started') this.watchShown(msg);
      this.emit('utterance', msg);
    } else if (msg.type === 'stats') this.emit('stats', msg);
    else if (msg.type === 'error') this.emit('error', msg);
  }

  append(bytes) { this.queue.push(bytes); this.pump(); }

  pump() {
    const sb = this.buffer;
    if (!sb || sb.updating || !this.queue.length || this.media.readyState !== 'open') return;
    try {
      // keep ~20 s of history so the buffer quota is never reached
      const t = this.video.currentTime;
      if (sb.buffered.length && t - sb.buffered.start(0) > 30) { sb.remove(0, t - 20); return; }
      sb.appendBuffer(this.queue.shift());
    } catch (err) { this.emit('error', { code: 'mse', message: String(err) }); }
  }

  // stay close to the live edge: speed up slightly when behind, jump when far behind
  keepLive() {
    const v = this.video, b = this.buffer?.buffered;
    if (!b || !b.length) return;
    const end = b.end(b.length - 1), lag = end - v.currentTime;
    if (v.currentTime < b.start(0) || lag > this.maxLatency) v.currentTime = Math.max(b.start(0), end - this.targetLatency);
    else v.playbackRate = lag > this.targetLatency + 0.15 ? 1.05 : 1.0;
    if (v.paused && v.readyState >= 2) v.play().catch(() => {});
    this.lag = lag;
  }

  // the server reports the stream time of the first speaking frame; fire 'shown' when the video reaches it
  watchShown(msg) {
    const sentAt = this.pending.get(msg.id) ?? this.lastFlushAt;
    const check = () => {
      if (!this.ws) return;
      if (this.video.currentTime >= msg.stream_t) {
        this.emit('shown', { id: msg.id, server_ms: msg.latency_ms, end_to_end_ms: sentAt ? Math.round(performance.now() - sentAt) : null });
      } else requestAnimationFrame(check);
    };
    check();
  }

  sendPcm16(int16) {
    if (this.ws?.readyState !== 1) return;
    if (!this.speaking) { this.speaking = true; this.firstAudioAt = performance.now(); }
    this.ws.send(int16.buffer.byteLength === int16.byteLength ? int16.buffer : int16.slice().buffer);
  }

  flush() {
    if (this.ws?.readyState !== 1 || !this.speaking) return;  // server ignores a flush without audio
    this.ws.send(JSON.stringify({ type: 'flush' }));
    this.speaking = false; this.lastFlushAt = this.firstAudioAt ?? performance.now();
    this.uttCount = (this.uttCount ?? 0) + 1; this.pending.set(this.uttCount, this.lastFlushAt);
  }

  interrupt() {
    if (this.ws?.readyState !== 1) return;
    this.ws.send(JSON.stringify({ type: 'interrupt' })); this.speaking = false;
  }

  /** Decode, resample to the session rate and send as one utterance. */
  async speakBuffer(arrayBuffer) {
    const tmp = new AudioContext(); const decoded = await tmp.decodeAudioData(arrayBuffer); tmp.close();
    const frames = Math.ceil(decoded.duration * this.sampleRate);
    const off = new OfflineAudioContext(1, frames, this.sampleRate);
    const src = off.createBufferSource(); src.buffer = decoded; src.connect(off.destination); src.start();
    const pcm = floatToPcm16((await off.startRendering()).getChannelData(0));
    const step = this.sampleRate / 2;  // 0.5 s chunks
    for (let i = 0; i < pcm.length; i += step) this.sendPcm16(pcm.slice(i, i + step));
    this.flush();
    return decoded.duration;
  }

  async speakBlob(blob) { return this.speakBuffer(await blob.arrayBuffer()); }
  async speakUrl(url) { return this.speakBuffer(await (await fetch(url)).arrayBuffer()); }

  /** Live microphone (push-to-talk): audio is streamed while held; stopMic() ends the utterance. */
  async startMic() {
    if (this.mic) return;
    const stream = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    const ctx = new AudioContext({ sampleRate: this.sampleRate });
    const url = URL.createObjectURL(new Blob([MIC_WORKLET], { type: 'application/javascript' }));
    await ctx.audioWorklet.addModule(url); URL.revokeObjectURL(url);
    const node = new AudioWorkletNode(ctx, 'musetalk-tap');
    let acc = [], n = 0; const chunk = this.sampleRate / 50; // 20 ms
    node.port.onmessage = e => {
      acc.push(e.data); n += e.data.length;
      if (n >= chunk) {
        const f = new Float32Array(n); let o = 0; for (const a of acc) { f.set(a, o); o += a.length; }
        this.sendPcm16(floatToPcm16(f)); acc = []; n = 0;
      }
    };
    ctx.createMediaStreamSource(stream).connect(node);
    this.mic = { stream, ctx, node };
  }

  stopMic() {
    if (!this.mic) return;
    this.mic.stream.getTracks().forEach(t => t.stop()); this.mic.node.disconnect(); this.mic.ctx.close();
    this.mic = null; this.flush();
  }

  cleanup() {
    clearInterval(this.timer); this.stopMic();
    this.buffer = null; this.queue = [];
    if (this.objectUrl) { URL.revokeObjectURL(this.objectUrl); this.objectUrl = null; }
    this.video.removeAttribute('src'); this.video.load();
    this.ws = null;
  }

  close() { const ws = this.ws; this.cleanup(); ws?.close(); this.setState('closed'); }
}

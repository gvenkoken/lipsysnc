// Musetalk canlı avatar akışı: WebSocket (/api/musetalk/live) + MediaSource.
// Giden: PCM16 mono ses ve {flush|interrupt}. Gelen: init olayı, fMP4 parçaları (H.264 + AAC), konuşma olayları.
// Konuşma yokken de akış sürer (avatar boşta döngüde bekler); ses videonun içindedir.

export type MuseTalkState = 'connecting' | 'live' | 'closed';
export type UtteranceEvent = { id: number; state: 'started' | 'ended'; stream_t: number; latency_ms?: number; interrupted?: boolean };
export type MuseTalkStats = { out_fps: number; gen_fps_busy: number | null; underruns: number; queued: number };
type Callbacks = {
  onState?: (state: MuseTalkState) => void;
  onUtterance?: (event: UtteranceEvent) => void;
  onStats?: (stats: MuseTalkStats) => void;
  onError?: (message: string, code?: string) => void;
};

export const MUSETALK_SAMPLE_RATE = 24000; // OpenAI TTS "pcm" çıktısıyla aynı
export const liveUrl = (location: { protocol: string; host: string }, sampleRate = MUSETALK_SAMPLE_RATE) =>
  `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/api/musetalk/live?sr=${sampleRate}`;

/** Float ses örneklerini PCM16'ya çevirir (taşmalar kırpılır). */
export function floatToPcm16(samples: Float32Array) {
  const out = new Int16Array(samples.length);
  for (let i = 0; i < samples.length; i++) { const v = Math.max(-1, Math.min(1, samples[i])); out[i] = v < 0 ? v * 0x8000 : v * 0x7fff; }
  return out;
}

export class MuseTalkClient {
  readonly sampleRate: number;
  callbacks: Callbacks = {};
  state: MuseTalkState = 'closed';
  /** Oynatma ile canlı uç arasındaki fark (sn). */
  lag = 0;
  private video: HTMLVideoElement;
  private url: string;
  private ws?: WebSocket;
  private media?: MediaSource;
  private objectUrl?: string;
  private buffer?: SourceBuffer;
  private queue: ArrayBuffer[] = [];
  private timer?: ReturnType<typeof setInterval>;
  private waits: { t: number; done: () => void }[] = [];
  private targetLatency = .18;
  private maxLatency = .8;

  constructor(video: HTMLVideoElement, url: string, sampleRate = MUSETALK_SAMPLE_RATE) { this.video = video; this.url = url; this.sampleRate = sampleRate; }

  get ready() { return this.state === 'live' && this.ws?.readyState === WebSocket.OPEN; }

  private setState(state: MuseTalkState) { this.state = state; this.callbacks.onState?.(state); }

  async connect() {
    if (this.ws) return;
    if (typeof MediaSource === 'undefined') throw new Error('Bu tarayıcı canlı video akışını desteklemiyor.');
    this.setState('connecting');
    const media = this.media = new MediaSource();
    this.objectUrl = URL.createObjectURL(media);
    this.video.src = this.objectUrl;
    await new Promise(resolve => media.addEventListener('sourceopen', resolve, { once: true }));
    const ws = this.ws = new WebSocket(this.url);
    ws.binaryType = 'arraybuffer';
    ws.onmessage = event => { if (typeof event.data === 'string') this.onJson(JSON.parse(event.data)); else this.append(event.data as ArrayBuffer); };
    ws.onclose = () => { if (this.ws === ws) { this.cleanup(); this.setState('closed'); } };
    await new Promise<void>((resolve, reject) => {
      ws.onopen = () => resolve();
      ws.onerror = () => reject(new Error('Musetalk sunucusuna bağlanılamadı.'));
    });
    this.timer = setInterval(() => this.tick(), 40);
  }

  private onJson(message: Record<string, unknown>) {
    if (message.type === 'init' && this.media && typeof message.mime === 'string') {
      if (!MediaSource.isTypeSupported(message.mime)) { this.callbacks.onError?.('Tarayıcı Musetalk video biçimini desteklemiyor.', 'codec'); return; }
      this.buffer = this.media.addSourceBuffer(message.mime);
      this.buffer.mode = 'segments';
      this.buffer.addEventListener('updateend', () => this.pump());
      this.setState('live');
      this.video.play().catch(() => this.callbacks.onError?.('Avatarı başlatmak için videoya tıklayın.', 'autoplay'));
    } else if (message.type === 'utterance') this.callbacks.onUtterance?.(message as unknown as UtteranceEvent);
    else if (message.type === 'stats') this.callbacks.onStats?.(message as unknown as MuseTalkStats);
    else if (message.type === 'error') this.callbacks.onError?.(String(message.message ?? 'Musetalk hatası.'), String(message.code ?? ''));
  }

  private append(bytes: ArrayBuffer) { this.queue.push(bytes); this.pump(); }

  private pump() {
    const sb = this.buffer;
    if (!sb || sb.updating || !this.queue.length || this.media?.readyState !== 'open') return;
    try {
      // ~20 sn geçmiş tutulur; tarayıcı tampon kotası dolmaz.
      const t = this.video.currentTime;
      if (sb.buffered.length && t - sb.buffered.start(0) > 30) { sb.remove(0, t - 20); return; }
      sb.appendBuffer(this.queue.shift()!);
    } catch (error) { this.callbacks.onError?.(`Video akışı oynatılamadı: ${(error as Error).message}`, 'mse'); }
  }

  /** Canlı uca yakın kal: biraz gerideyse hafif hızlan, çok gerideyse atla. Bekleyen zaman noktalarını tetikle. */
  private tick() {
    const v = this.video, b = this.buffer?.buffered;
    if (b && b.length) {
      const end = b.end(b.length - 1), lag = end - v.currentTime;
      if (v.currentTime < b.start(0) || lag > this.maxLatency) v.currentTime = Math.max(b.start(0), end - this.targetLatency);
      else v.playbackRate = lag > this.targetLatency + .1 ? 1.06 : 1;
      if (v.paused && v.readyState >= 2) void v.play().catch(() => {});
      this.lag = lag;
    }
    if (!this.waits.length) return;
    const now = v.currentTime, due = this.waits.filter(item => now >= item.t);
    if (due.length) { this.waits = this.waits.filter(item => now < item.t); for (const item of due) item.done(); }
  }

  /** Video bu akış zamanına (sn) geldiğinde çağrılır. */
  at(streamTime: number, done: () => void) { this.waits.push({ t: streamTime, done }); }

  sendPcm16(samples: Int16Array) {
    if (!this.ready || !samples.length) return false;
    this.ws!.send(samples.byteOffset === 0 && samples.byteLength === samples.buffer.byteLength ? samples.buffer : samples.slice().buffer);
    return true;
  }
  flush() { if (this.ready) this.ws!.send(JSON.stringify({ type: 'flush' })); }
  interrupt() { if (this.ready) this.ws!.send(JSON.stringify({ type: 'interrupt' })); }
  resume() { void this.video.play().catch(() => {}); }

  private cleanup() {
    clearInterval(this.timer); this.timer = undefined;
    const waits = this.waits; this.waits = []; for (const item of waits) item.done();
    this.buffer = undefined; this.queue = []; this.media = undefined;
    if (this.objectUrl) { URL.revokeObjectURL(this.objectUrl); this.objectUrl = undefined; }
    this.video.removeAttribute('src'); this.video.load();
    this.ws = undefined;
  }

  close() { const ws = this.ws; this.cleanup(); ws?.close(); this.setState('closed'); }
}

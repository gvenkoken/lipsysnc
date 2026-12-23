// Musetalk canlı avatar akışı: WebSocket (/api/musetalk/live) + MediaSource.
// Giden: PCM16 mono ses ve {flush|interrupt}. Gelen: init olayı, fMP4 parçaları (H.264 + AAC), konuşma olayları.
// Konuşma yokken de akış sürer (avatar boşta döngüde bekler); ses videonun içindedir.
// Bağlantı her an kopabilir: akış başlamaz ya da durursa istemci kendini kapatır ("closed"); yeniden bağlanmayı
// MuseTalkAvatar yönetir. Aynı istemci close() sonrasında connect() ile yeniden kullanılabilir.

export type MuseTalkState = 'connecting' | 'live' | 'closed';
export type UtteranceEvent = { id: number; state: 'started' | 'ended'; stream_t: number; latency_ms?: number; interrupted?: boolean };
export type MuseTalkStats = { out_fps: number; gen_fps_busy: number | null; underruns: number; queued: number };
type Callbacks = {
  onState?: (state: MuseTalkState) => void;
  onUtterance?: (event: UtteranceEvent) => void;
  onStats?: (stats: MuseTalkStats) => void;
  onError?: (message: string, code?: string) => void;
};

export const MUSETALK_SAMPLE_RATE = 24000; // OpenAI gerçek zamanlı modelinin ses çıkışıyla aynı
const CONNECT_TIMEOUT = 8000;  // ms: bağlantı açıldıktan sonra video akışı bu sürede başlamalı
const STALL_TIMEOUT = 4000;    // ms: canlıyken bu kadar süre veri gelmezse bağlantı kopmuş sayılır
const CATCH_UP_FROM = .28, CATCH_UP_TO = .2, CATCH_UP_RATE = 1.08;   // sn, sn, oynatma hızı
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
  private deadline?: ReturnType<typeof setTimeout>;
  private lastData = 0;
  private waits: { t: number; done: () => void }[] = [];
  private targetLatency = .18;
  private maxLatency = .8;
  // Canlı uca yaklaşma: son 1 sn'nin en küçük gecikmesi (tamponun gerçek payı) izlenir. Pay CATCH_UP_FROM'u aşınca
  // CATCH_UP_TO'ya inene dek hafifçe hızlanılır; eşikler ayrı olduğu için hız sürekli değişip sesi bozmaz.
  private recent: number[] = [];
  private fast = false;
  /** Oynatma her takıldığında (ağ dalgalı) pay bu kadar büyütülür; bağlantı yenilenince sıfırlanır. */
  private cushion = 0;

  constructor(video: HTMLVideoElement, url: string, sampleRate = MUSETALK_SAMPLE_RATE) {
    this.video = video; this.url = url; this.sampleRate = sampleRate;
    video.addEventListener('waiting', () => { if (this.state === 'live' && this.recent.length === 25) this.cushion = Math.min(.3, this.cushion + .05); });
  }

  get ready() { return this.state === 'live' && this.ws?.readyState === WebSocket.OPEN; }

  private setState(state: MuseTalkState) { this.state = state; this.callbacks.onState?.(state); }

  /** Hata bildirir ve bağlantıyı kapatır. */
  private fail(message: string, code: string) { this.callbacks.onError?.(message, code); this.close(); }

  /** Bağlanır. Sonuç durumdan izlenir: akış başlayınca "live", başlamaz ya da koparsa "closed". */
  async connect() {
    if (this.state !== 'closed') return;
    if (typeof MediaSource === 'undefined') { this.callbacks.onError?.('Bu tarayıcı canlı video akışını desteklemiyor.', 'unsupported'); return; }
    this.setState('connecting');
    const media = this.media = new MediaSource();
    this.objectUrl = URL.createObjectURL(media);
    this.video.src = this.objectUrl;
    this.deadline = setTimeout(() => { if (this.media === media && this.state === 'connecting') this.fail('Musetalk video akışı başlamadı.', 'timeout'); }, CONNECT_TIMEOUT);
    await new Promise(resolve => media.addEventListener('sourceopen', resolve, { once: true }));
    if (this.media !== media) return;                               // beklerken kapatıldı
    const ws = this.ws = new WebSocket(this.url);
    ws.binaryType = 'arraybuffer';
    ws.onmessage = event => { if (this.ws !== ws) return; if (typeof event.data === 'string') this.onJson(JSON.parse(event.data)); else this.append(event.data as ArrayBuffer); };
    ws.onerror = () => { if (this.ws === ws && this.state === 'connecting') this.callbacks.onError?.('Musetalk sunucusuna bağlanılamadı.', 'connection'); };
    ws.onclose = () => { if (this.ws === ws) { this.cleanup(); this.setState('closed'); } };
    this.timer = setInterval(() => this.tick(), 40);
  }

  private onJson(message: Record<string, unknown>) {
    if (message.type === 'init' && this.media && typeof message.mime === 'string') {
      if (this.buffer) return;
      if (!MediaSource.isTypeSupported(message.mime)) { this.fail('Tarayıcı Musetalk video biçimini desteklemiyor.', 'unsupported'); return; }
      this.buffer = this.media.addSourceBuffer(message.mime);
      this.buffer.mode = 'segments';
      this.buffer.addEventListener('updateend', () => this.pump());
      clearTimeout(this.deadline); this.lastData = performance.now();
      this.setState('live');
      this.video.play().catch(() => this.callbacks.onError?.('Avatarı başlatmak için videoya tıklayın.', 'autoplay'));
    } else if (message.type === 'utterance') this.callbacks.onUtterance?.(message as unknown as UtteranceEvent);
    else if (message.type === 'stats') this.callbacks.onStats?.(message as unknown as MuseTalkStats);
    else if (message.type === 'error') this.callbacks.onError?.(String(message.message ?? 'Musetalk hatası.'), String(message.code ?? ''));
  }

  private append(bytes: ArrayBuffer) { this.lastData = performance.now(); this.queue.push(bytes); this.pump(); }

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
    if (this.state === 'live' && (this.video.error || this.media?.readyState !== 'open')) { this.fail('Musetalk videosu oynatılamadı.', 'mse'); return; }
    if (this.state === 'live' && performance.now() - this.lastData > STALL_TIMEOUT) { this.fail('Musetalk video akışı durdu.', 'stalled'); return; }
    const v = this.video, b = this.buffer?.buffered;
    if (b && b.length) {
      const end = b.end(b.length - 1), lag = end - v.currentTime;
      this.recent.push(lag); if (this.recent.length > 25) this.recent.shift();
      const margin = Math.min(...this.recent);
      if (v.currentTime < b.start(0) || lag > this.maxLatency) { v.currentTime = Math.max(b.start(0), end - this.targetLatency); this.recent = []; this.fast = false; }
      else if (this.recent.length === 25 && (this.fast ? margin <= CATCH_UP_TO + this.cushion : margin > CATCH_UP_FROM + this.cushion)) this.fast = !this.fast;
      v.playbackRate = this.fast ? CATCH_UP_RATE : 1;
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
    clearInterval(this.timer); this.timer = undefined; clearTimeout(this.deadline); this.deadline = undefined;
    const waits = this.waits; this.waits = []; for (const item of waits) item.done();
    this.buffer = undefined; this.queue = []; this.media = undefined; this.recent = []; this.fast = false; this.cushion = 0;
    if (this.objectUrl) { URL.revokeObjectURL(this.objectUrl); this.objectUrl = undefined; }
    this.video.removeAttribute('src'); this.video.load();
    this.ws = undefined;
  }

  close() { if (this.state === 'closed') return; const ws = this.ws; this.cleanup(); ws?.close(); this.setState('closed'); }
}

// Musetalk oynatıcısı: sohbet hattının (assistant.ts) beklediği oynatıcı arayüzü.
// Her TTS cümlesi bir "konuşma" olarak sunucuya gider; ses tarayıcıda çalınmaz, videonun içinde gelir.
// play() sözü, video o konuşmanın sonuna geldiğinde çözülür; onStart, ağız ekranda hareket etmeye başladığında çağrılır.
import type { SpeechPlayer } from '../chat/assistant.ts';
import { floatToPcm16, type MuseTalkClient, type UtteranceEvent } from './client.ts';

type Pending = { id: number; onStart?: () => void; resolve: () => void; started: boolean };

/** AudioBuffer'ı tek kanal, verilen örnekleme hızında PCM16'ya çevirir. */
export async function bufferToPcm16(buffer: AudioBuffer, sampleRate: number) {
  if (buffer.sampleRate === sampleRate && buffer.numberOfChannels === 1) return floatToPcm16(buffer.getChannelData(0));
  const frames = Math.max(1, Math.ceil(buffer.duration * sampleRate));
  const offline = new OfflineAudioContext(1, frames, sampleRate);
  const source = offline.createBufferSource(); source.buffer = buffer; source.connect(offline.destination); source.start();
  return floatToPcm16((await offline.startRendering()).getChannelData(0));
}

/** TTS cümlelerinin başındaki ve sonundaki sessizliği kısaltır: cümle araları eşit ve kısa olur, ilk ses daha erken başlar.
 *  Cümle içindeki duraklar aynen kalır. 10 ms'lik dilimlerle çalışır; ses parça parça verilebilir. */
export class SilenceTrimmer {
  private frame: number; private lead: number; private tail: number; private threshold: number;
  private rest = new Int16Array(0);          // dilime tamamlanmamış örnekler
  private quiet: Int16Array[] = [];          // henüz gönderilmemiş sessiz dilimler
  private started = false;
  constructor(sampleRate: number, options: { lead?: number; tail?: number; threshold?: number } = {}) {
    this.frame = Math.round(sampleRate / 100);
    this.lead = Math.round((options.lead ?? .04) * 100); this.tail = Math.round((options.tail ?? .3) * 100); this.threshold = (options.threshold ?? .008) * 32768;
  }
  private loud(frame: Int16Array) { let sum = 0; for (let i = 0; i < frame.length; i++) sum += frame[i] * frame[i]; return Math.sqrt(sum / frame.length) > this.threshold; }
  private join(parts: Int16Array[]) { const out = new Int16Array(parts.reduce((sum, part) => sum + part.length, 0)); let at = 0; for (const part of parts) { out.set(part, at); at += part.length; } return out; }
  /** Yeni ses parçası verir; gönderilmeye hazır örnekleri döndürür (boş olabilir). */
  push(samples: Int16Array) {
    const all = this.rest.length ? this.join([this.rest, samples]) : samples, out: Int16Array[] = [];
    let at = 0;
    for (; at + this.frame <= all.length; at += this.frame) {
      const frame = all.slice(at, at + this.frame);
      if (!this.loud(frame)) { this.quiet.push(frame); continue; }
      // Söz başlamadan önceki sessizlikten yalnızca kısa bir pay kalır; cümle içi duraklar olduğu gibi geçer
      out.push(...(this.started ? this.quiet : this.quiet.slice(-this.lead)), frame); this.quiet = []; this.started = true;
    }
    this.rest = all.slice(at);
    return this.join(out);
  }
  /** Cümle bitti: sondaki sessizlikten en çok `tail` kadarı gönderilir. */
  end() {
    const out = this.started ? this.join(this.quiet.slice(0, this.tail)) : new Int16Array(0);
    this.quiet = []; this.rest = new Int16Array(0); this.started = false;
    return out;
  }
}

export class MuseTalkPlayer implements SpeechPlayer {
  private client: MuseTalkClient;
  private context?: AudioContext;
  private pending: Pending[] = [];
  /** Sunucu konuşmalara 1'den başlayarak sırayla numara verir; her play() bir konuşmadır. */
  private sent = 0;
  onMouthStart?: (at: number) => void;
  onState?: (state: 'speaking' | 'idle') => void;
  private speakingNow = false;
  /** stop() her çağrıldığında artar: süren ses aktarımları kendini durdurur. */
  private epoch = 0;

  constructor(client: MuseTalkClient) {
    this.client = client;
    client.callbacks.onUtterance = event => this.onUtterance(event);
  }

  /** TTS sesini çözmek ve mikrofon kaydı için ortak AudioContext (ses buradan çalınmaz). */
  async prepareAudio() {
    this.context ??= new AudioContext({ latencyHint: 'interactive' });
    if (this.context.state !== 'running') await this.context.resume();
    this.client.resume();
    return this.context;
  }

  get speaking() { return this.pending.length > 0; }

  async play(buffer: AudioBuffer, _timings: unknown, onStart?: () => void): Promise<void> {
    const samples = await bufferToPcm16(buffer, this.client.sampleRate);
    // Avatar bağlı değilse yanıt yine metin olarak görünür.
    if (!this.client.sendPcm16(samples)) { onStart?.(); return; }
    this.client.flush();
    const id = ++this.sent;
    return new Promise<void>(resolve => { this.pending.push({ id, onStart, resolve, started: false }); });
  }

  get streamRate() { return this.client.sampleRate; }

  /** TTS sesini geldikçe sunucuya aktarır: avatar, cümlenin tamamı inmeden konuşmaya başlar. */
  stream(source: ReadableStream<Uint8Array>, onStart?: () => void) {
    let finish!: () => void; const done = new Promise<void>(resolve => { finish = resolve; });
    const epoch = this.epoch;
    const sent = (async () => {
      const reader = source.getReader(), trimmer = new SilenceTrimmer(this.client.sampleRate); let item: Pending | undefined, carry: Uint8Array | undefined;
      const send = (samples: Int16Array) => {
        if (!samples.length) return true;
        if (!this.client.sendPcm16(samples)) return false;
        if (!item) { item = { id: ++this.sent, onStart, resolve: finish, started: false }; this.pending.push(item); }   // sunucu ilk seste yeni konuşma açar
        return true;
      };
      try {
        for (;;) {
          const { value, done: end } = await reader.read();
          if (end || epoch !== this.epoch) break;
          if (!value?.length) continue;
          let bytes = value;
          if (carry) { bytes = new Uint8Array(carry.length + value.length); bytes.set(carry); bytes.set(value, carry.length); carry = undefined; }
          const even = bytes.length & ~1;                           // PCM16: örnek ikiye bölünmüş gelebilir
          if (bytes.length > even) carry = bytes.slice(even);
          if (!even) continue;
          if (!send(trimmer.push(new Int16Array(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + even))))) break;
        }
      } catch { /* ses yarıda kesildiyse gelen kadarı konuşulur */ } finally { void reader.cancel().catch(() => {}); }
      if (epoch !== this.epoch) { finish(); return; }
      send(trimmer.end());
      if (item) this.client.flush(); else { onStart?.(); finish(); }   // avatar bağlı değilse yanıt yine metin olarak görünür
    })();
    return { sent, done };
  }

  private onUtterance(event: UtteranceEvent) {
    const item = this.pending.find(entry => entry.id === event.id);
    if (!item) return;
    if (event.state === 'started') this.client.at(event.stream_t, () => {
      if (item.started || !this.pending.includes(item)) return;
      item.started = true; item.onStart?.(); this.onMouthStart?.(performance.now()); this.setSpeaking(true);
    });
    else this.client.at(event.stream_t, () => this.finish(item));
  }

  private finish(item: Pending) {
    if (!item.started) item.onStart?.();
    this.pending = this.pending.filter(entry => entry !== item); item.resolve();
    if (!this.pending.length) this.setSpeaking(false);
  }

  private setSpeaking(value: boolean) { if (value !== this.speakingNow) { this.speakingNow = value; this.onState?.(value ? 'speaking' : 'idle'); } }

  /** Söz kesme: sunucudaki kuyruk boşaltılır, avatar boşta döngüye döner. */
  stop() {
    this.epoch++;
    if (this.pending.length) this.client.interrupt();
    const pending = this.pending; this.pending = [];
    for (const item of pending) item.resolve();
    this.setSpeaking(false);
  }

  dispose() { this.stop(); void this.context?.close(); this.context = undefined; }
}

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
      const reader = source.getReader(); let item: Pending | undefined, carry: Uint8Array | undefined;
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
          if (!this.client.sendPcm16(new Int16Array(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + even)))) break;
          if (!item) { item = { id: ++this.sent, onStart, resolve: finish, started: false }; this.pending.push(item); }   // sunucu ilk seste yeni konuşma açar
        }
      } catch { /* ses yarıda kesildiyse gelen kadarı konuşulur */ } finally { void reader.cancel().catch(() => {}); }
      if (epoch !== this.epoch) { finish(); return; }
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

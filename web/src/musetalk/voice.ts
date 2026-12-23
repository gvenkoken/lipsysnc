// Musetalk sesi: OpenAI gerçek zamanlı modelinin yanıt sesi tarayıcıda çalınmaz; yakalanır ve PCM16 olarak
// Musetalk sunucusuna akıtılır, dudak senkronlu videonun içinde geri gelir (tek ses kaynağı video olur).
// Yanıt, cümle aralarındaki duraklardan bölünerek kısa "konuşma"lar hâlinde gider (sunucu kısa konuşmaları daha rahat
// yetiştirir, olası gecikme her durakta sıfırlanır): durakta ve model sesi bitirince flush, söz kesilince interrupt.
import { floatToPcm16, type MuseTalkClient, type UtteranceEvent } from './client.ts';

type GateStep = { opened: boolean; audio?: Int16Array; closed: boolean };
const IDLE: GateStep = { opened: false, closed: false };

/** Yakalanan ses akışından yanıtı ayırır: ne zaman gönderileceğine ve konuşmanın ne zaman kapanacağına karar verir.
 *  Uzak ses hattı sürekli akar (yanıt yokken sessizlik); yalnızca model konuşurken gelen ses sunucuya gider.
 *  Konuşma `splitAfter` ms'yi geçtiyse ilk `splitPause` ms'lik durakta kapanır; sıradaki ses yeni konuşma açar. */
export class SpeechGate {
  private rate: number; private threshold: number; private preroll: number; private tail: number; private maxQuiet: number;
  private splitAfter: number; private splitPause: number; private maxIdle: number;
  private idle = 0;                        // yanıt sürerken konuşma kapalı geçen süre (ms)
  private armed = false; private open = false; private ending = false;
  private length = 0;                      // açık konuşmanın süresi (ms)
  private quiet = 0;                       // açık konuşmanın sonundaki sessizlik (ms)
  private ring: Int16Array[] = [];         // konuşma açılmadan hemen önceki ses: ilk hece kırpılmaz
  constructor(sampleRate: number, options: { threshold?: number; preroll?: number; tail?: number; maxQuiet?: number; splitAfter?: number; splitPause?: number; maxIdle?: number } = {}) {
    this.rate = sampleRate; this.threshold = (options.threshold ?? .006) * 32768;
    this.preroll = options.preroll ?? 60; this.tail = options.tail ?? 200; this.maxQuiet = options.maxQuiet ?? 1200;
    this.splitAfter = options.splitAfter ?? 4000; this.splitPause = options.splitPause ?? 240; this.maxIdle = options.maxIdle ?? 15000;
  }
  get active() { return this.open; }
  /** Yanıt sürüyor mu? (model sesi başladı; bitmedi, kesilmedi) */
  get responding() { return this.armed; }
  /** Model yanıt sesini göndermeye başladı. */
  begin() { this.armed = true; this.ending = false; this.idle = 0; }
  /** Model sesi bitirdi: yoldaki son ses de geçip sessizlik gelince konuşma kapanır. */
  end() { if (this.open) this.ending = true; else this.armed = false; }
  /** Söz kesildi: yoldaki ses atılır, sıradaki yanıta kadar hiçbir şey gönderilmez. */
  cut() { this.armed = this.open = this.ending = false; this.quiet = 0; this.ring = []; }
  private loud(samples: Int16Array) { let sum = 0; for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i]; return Math.sqrt(sum / Math.max(1, samples.length)) > this.threshold; }
  /** Yeni ses dilimi (≈20 ms). opened: yeni konuşma açıldı; audio: gönderilecek ses; closed: konuşma bitti (flush). */
  push(samples: Int16Array): GateStep {
    const ms = samples.length / this.rate * 1000, loud = this.loud(samples);
    if (!this.open) {
      if (!this.armed) return IDLE;
      // Model yanıtın ortasında birkaç saniye susabilir; kapı açık bekler. "Bitti" olayı kaçtıysa yanıt sonsuza dek
      // sürüyor sayılmaz: çok uzun sessizlikte kapı kendiliğinden kapanır.
      if (loud) this.idle = 0; else if ((this.idle += ms) >= this.maxIdle) { this.armed = false; this.ring = []; return IDLE; }
      this.ring.push(samples);
      while (this.ring.length > 1 && (this.ring.reduce((sum, part) => sum + part.length, 0) - this.ring[0].length) / this.rate * 1000 >= this.preroll) this.ring.shift();
      if (!loud) return IDLE;
      const audio = new Int16Array(this.ring.reduce((sum, part) => sum + part.length, 0)); let at = 0;
      for (const part of this.ring) { audio.set(part, at); at += part.length; }
      this.open = true; this.quiet = 0; this.length = audio.length / this.rate * 1000; this.ring = [];
      return { opened: true, audio, closed: false };
    }
    this.length += ms; this.quiet = loud ? 0 : this.quiet + ms;
    // Model "bitti" dediyse kısa bir sessizlik yeter. Yanıt sürerken: konuşma uzadıysa cümle arası durak, uzamadıysa
    // (ya da "bitti" olayı kaçtıysa) uzun bir sessizlik konuşmayı kapatır.
    const closed = this.quiet >= (this.ending ? this.tail : this.length - this.quiet >= this.splitAfter ? this.splitPause : this.maxQuiet);
    if (closed) { this.open = false; this.idle = this.quiet; this.quiet = 0; if (this.ending) this.armed = this.ending = false; }
    return { opened: false, audio: samples, closed };
  }
}

// Ses iş parçacığında çalışır: 20 ms'lik (24 kHz'de 480 örnek) dilimler hâlinde ana iş parçacığına verir.
const CAPTURE = `class PmiCapture extends AudioWorkletProcessor{constructor(){super();this.buffer=new Float32Array(Math.round(sampleRate/50));this.filled=0}process(inputs){const input=inputs[0]&&inputs[0][0];if(input)for(let i=0;i<input.length;i++){this.buffer[this.filled++]=input[i];if(this.filled===this.buffer.length){this.port.postMessage(this.buffer.slice());this.filled=0}}return true}}registerProcessor('pmi-capture',PmiCapture)`;

type Pending = { id: number; started: boolean };

export class MuseTalkVoice {
  private client: MuseTalkClient;
  private gate: SpeechGate;
  private context?: AudioContext;
  private module?: Promise<void>;
  private nodes: AudioNode[] = [];
  private sink?: HTMLAudioElement;
  private generation = 0;
  private pending: Pending[] = [];
  /** Sunucu konuşmalara bağlantı başına 1'den başlayarak sırayla numara verir. */
  private sent = 0;
  /** Açık konuşma sunucuya gidiyor mu? Avatar bağlı değilken yanıt yalnızca metin olarak görünür. */
  private live = false;
  private speakingNow = false;
  onState?: (state: 'speaking' | 'idle') => void;
  /** Ağız ekranda hareket etmeye başladığında (performance.now()). */
  onMouthStart?: (at: number) => void;

  constructor(client: MuseTalkClient) {
    this.client = client; this.gate = new SpeechGate(client.sampleRate);
    client.callbacks.onUtterance = event => this.onUtterance(event);
  }

  get speaking() { return this.speakingNow; }

  /** Modelin ses hattını bağlar. Ses hoparlöre verilmez; yalnızca yakalanıp Musetalk'a aktarılır. */
  async attach(stream: MediaStream) {
    this.detach();
    const generation = this.generation;
    const context = this.context ??= new AudioContext({ sampleRate: this.client.sampleRate, latencyHint: 'interactive' });
    this.module ??= (async () => { const url = URL.createObjectURL(new Blob([CAPTURE], { type: 'text/javascript' })); try { await context.audioWorklet.addModule(url); } finally { URL.revokeObjectURL(url); } })();
    await Promise.all([this.module, context.resume()]);
    if (generation !== this.generation) return;
    // Chromium uzak WebRTC sesini ancak çalan bir medya öğesi varsa verir. Öğe sessizdir: duyulan ses videodan gelir.
    const sink = this.sink = new Audio(); sink.srcObject = stream; sink.volume = 0; void sink.play().catch(() => {});
    const source = context.createMediaStreamSource(stream), capture = new AudioWorkletNode(context, 'pmi-capture'), silent = context.createGain();
    silent.gain.value = 0;                                           // düğümün işlenmesi için çıkışa bağlanır, ses vermez
    // Chromium, çıkışı 30 sn boyunca tam sessiz kalan ses bağlamını zamanlayıcıyla çalışan sahte çıkışa alır; bağlam o zaman
    // gerçek zamandan yavaş işler ve yakalanan ses eksilir. Duyulmayan (−100 dB) sabit bir sinyal bağlamı gerçek çıkışta tutar.
    const awake = context.createConstantSource(); awake.offset.value = 1e-5; awake.start();
    capture.port.onmessage = event => { if (generation === this.generation) this.feed(floatToPcm16(event.data as Float32Array)); };
    source.connect(capture); capture.connect(silent); silent.connect(context.destination); awake.connect(context.destination);
    this.nodes = [source, capture, silent, awake];
  }

  detach() {
    this.generation++; this.cut();
    for (const node of this.nodes) node.disconnect(); this.nodes = [];
    if (this.sink) { this.sink.pause(); this.sink.srcObject = null; this.sink = undefined; }
  }

  /** Model yanıt sesini göndermeye başladı / bitirdi. */
  begin() { this.gate.begin(); }
  end() { this.gate.end(); this.settle(); }

  /** Söz kesme: sunucudaki kuyruk boşaltılır, avatar boşta döngüye döner; modelden yolda olan ses atılır. */
  cut() {
    this.gate.cut(); this.live = false;
    if (this.pending.length) this.client.interrupt();
    this.pending = []; this.setSpeaking(false);
  }

  /** Avatar bağlantısı koptu: bekleyen konuşmalar sonlanır, numaralar yeni bağlantıyla baştan başlar. */
  reset() { this.gate.cut(); this.live = false; this.pending = []; this.sent = 0; this.setSpeaking(false); }

  /** Yakalanan ses dilimi (PCM16, istemcinin örnekleme hızında). */
  feed(samples: Int16Array) {
    const step = this.gate.push(samples);
    if (step.opened) { this.live = this.client.ready; if (this.live) this.pending.push({ id: ++this.sent, started: false }); }   // sunucu ilk seste yeni konuşma açar
    if (step.audio && this.live && !this.client.sendPcm16(step.audio)) this.live = false;
    if (step.closed && this.live) { this.client.flush(); this.live = false; }
    this.settle();
  }

  /** "Konuşuyor" durumu, ekranda bekleyen konuşma kalmayınca ve model yanıtı bitirince sona erer (cümle aralarında değişmez). */
  private settle() { if (this.speakingNow && !this.pending.length && !this.gate.responding) this.setSpeaking(false); }

  private onUtterance(event: UtteranceEvent) {
    const item = this.pending.find(entry => entry.id === event.id);
    if (!item) return;
    // Olaylar akış zamanıyla gelir: video o ana ulaştığında uygulanır.
    if (event.state === 'started') this.client.at(event.stream_t, () => {
      if (item.started || !this.pending.includes(item)) return;
      item.started = true; this.onMouthStart?.(performance.now()); this.setSpeaking(true);
    });
    else this.client.at(event.stream_t, () => {
      if (!this.pending.includes(item)) return;
      this.pending = this.pending.filter(entry => entry !== item); this.settle();
    });
  }

  private setSpeaking(value: boolean) { if (value !== this.speakingNow) { this.speakingNow = value; this.onState?.(value ? 'speaking' : 'idle'); } }

  dispose() { this.detach(); void this.context?.close(); this.context = undefined; this.module = undefined; }
}

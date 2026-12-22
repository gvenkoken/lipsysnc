import { MouthQuantizer } from './poses';
import { MouthDynamics, bands } from './spectral';

const OUTPUT_DELAY = 0.09;   // sn: ağız yumuşatması kadar; ses bu kadar geç duyulur, böylece ağız sesten geri kalmaz

// Playback and incoming WebRTC audio share one driver: the mouth follows the spectrum of the sound
// (openness, round/wide shape, closures), not just its loudness.
export class AudioLipSync {
  private context?: AudioContext;
  private analyser?: AnalyserNode;
  private output?: DelayNode;
  private sources = new WeakMap<HTMLMediaElement, MediaElementAudioSourceNode>();
  private active?: HTMLMediaElement;
  private streamPlayer?: HTMLAudioElement;
  private node?: AudioNode;
  private raf = 0;
  private generation = 0;
  private onFrame: (frame: number) => void;
  private onState: (speaking: boolean) => void;

  constructor(onFrame: (frame: number) => void, onState: (speaking: boolean) => void) { this.onFrame = onFrame; this.onState = onState; }

  async prepare() {
    this.context ??= new AudioContext();
    if (!this.analyser) {
      this.analyser = this.context.createAnalyser(); this.analyser.fftSize = 2048; this.analyser.smoothingTimeConstant = 0;
      this.output = this.context.createDelay(0.2); this.output.delayTime.value = OUTPUT_DELAY; this.output.connect(this.context.destination);
    }
    await this.context.resume();
  }

  /** Her çağrıda analizörden o anki ağız karesini ve ses seviyesini okur. */
  private meter() {
    const analyser = this.analyser!, rate = this.context!.sampleRate;
    const spectrum = new Float32Array(analyser.frequencyBinCount), wave = new Float32Array(1024);
    const dynamics = new MouthDynamics(), quantizer = new MouthQuantizer();
    return (dtMs: number) => {
      analyser.getFloatFrequencyData(spectrum); analyser.getFloatTimeDomainData(wave);
      let power = 0; for (const value of wave) power += value * value;
      const rms = Math.sqrt(power / wave.length), mouth = dynamics.step(bands(spectrum, rate), rms, dtMs);
      return { frame: quantizer.frame(mouth.open, mouth.shape), rms };
    };
  }

  async playStream(stream: MediaStream) {
    const previous = this.active;
    this.stop(); previous?.pause();
    const generation = ++this.generation;
    try {
      // Chromium needs a playing media element to pull remote WebRTC audio.
      // Keep that element silent; the analyser graph is the audible output.
      const player = new Audio(); this.streamPlayer = player;
      player.srcObject = stream; player.volume = 0;
      await Promise.all([this.prepare(), player.play()]);
      if (generation !== this.generation) return;
      const source = this.context!.createMediaStreamSource(stream);
      source.connect(this.analyser!); source.connect(this.output!); this.node = source;
      const measure = this.meter();
      let last = -1, speaking = false, lastSound = 0, before = 0;
      const tick = (now: number) => {
        if (generation !== this.generation) return;
        const { frame, rms } = measure(before ? now - before : 16); before = now;
        if (frame !== last) { last = frame; this.onFrame(frame); }
        if (rms > .01) lastSound = now;
        const next = lastSound > 0 && now - lastSound < 220;
        if (next !== speaking) { speaking = next; this.onState(speaking); }
        this.raf = requestAnimationFrame(tick);
      };
      this.raf = requestAnimationFrame(tick);
    } catch {
      if (generation !== this.generation) return;
      this.stop();
      throw new Error('Yanıt sesi açılamadı. Canlı konuşmayı yeniden başlatın.');
    }
  }

  async play(element: HTMLMediaElement) {
    const previous = this.active;
    this.stop(); previous?.pause();
    const generation = ++this.generation;
    this.active = element;
    try {
      await this.prepare();
      if (generation !== this.generation || element.paused) return;
      let source = this.sources.get(element);
      if (!source) { source = this.context!.createMediaElementSource(element); this.sources.set(element, source); }
      source.connect(this.analyser!); source.connect(this.output!); this.node = source;
      const measure = this.meter();
      let last = -1, before = 0;
      this.onState(true);
      const tick = () => {
        if (generation !== this.generation) return;
        const now = performance.now(), { frame } = measure(before ? now - before : 16); before = now;
        if (frame !== last) { last = frame; this.onFrame(frame); }
        this.raf = requestAnimationFrame(tick);
      };
      tick();
    } catch {
      // Native playback remains available when Web Audio analysis is unavailable.
      if (generation === this.generation) this.stop();
    }
  }

  stop(element?: HTMLMediaElement) {
    if (element && element !== this.active) return;
    this.generation++; cancelAnimationFrame(this.raf); this.node?.disconnect(); this.node = undefined;
    if (this.streamPlayer) { this.streamPlayer.pause(); this.streamPlayer.srcObject = null; this.streamPlayer = undefined; }
    this.active = undefined; this.onFrame(1); this.onState(false);
  }

  dispose() { this.stop(); void this.context?.close(); this.context = undefined; this.analyser = undefined; this.output = undefined; this.sources = new WeakMap(); }
}

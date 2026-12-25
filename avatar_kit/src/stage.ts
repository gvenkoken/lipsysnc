import type { MouthRenderer } from './renderer';
import { EyeMotion, eyeMix } from './eyes';
import { HeadMotion } from './head';
import { frameOpenness, frameShape, mouthMix, speechSmile } from './poses';
import type { LiveMode } from './mode';

/**
 * Avatarın çizim döngüsü; arayüz kütüphanesinden bağımsızdır. `frame` (ağız karesi) ve `mode` dışarıdan yazılır,
 * göz, baş, nefes ve gülümseme burada üretilir. Tek döngü: her karede örneklenir, değişiklik yoksa çizilmez.
 */
export class AvatarStage {
  /** Ağız karesi: AudioLipSync'in onFrame ile verdiği kimlik (1 = kapalı). */
  frame = 1;
  mode: LiveMode = 'idle';
  /** Göz karesi değiştiğinde çağrılır (isteğe bağlı; izleme ve test için). */
  onEye?: (frame: number) => void;
  private ctx: CanvasRenderingContext2D;
  private rig: MouthRenderer;
  private eyes = new EyeMotion();
  private head = new HeadMotion();
  private preference = matchMedia('(prefers-reduced-motion: reduce)');
  private raf = 0; private running = false;
  private before = 0; private since = 0; private lastMode = ''; private lastEye = -1; private drawn = '';
  // Ağız ve ifade durumu mod değişiminde sıfırlanmaz: konuşma bitince gülümseme ve dudaklar sıçramadan sürer
  private position = 0; private shape = 0; private smile = 0; private lastOpen = -1e9;

  constructor(canvas: HTMLCanvasElement, rig: MouthRenderer) {
    this.rig = rig;
    const { width, height } = rig.manifest.canvas;
    if (canvas.width !== width) canvas.width = width;
    if (canvas.height !== height) canvas.height = height;
    this.ctx = canvas.getContext('2d')!;
  }

  start() {
    if (this.running) return;
    this.running = true;
    document.addEventListener('visibilitychange', this.resume); this.preference.addEventListener('change', this.resume);
    this.raf = requestAnimationFrame(this.tick);
  }

  stop() {
    this.running = false; cancelAnimationFrame(this.raf);
    document.removeEventListener('visibilitychange', this.resume); this.preference.removeEventListener('change', this.resume);
  }

  private resume = () => {
    cancelAnimationFrame(this.raf); this.eyes.reset(performance.now()); this.head.reset();
    if (this.running && !document.hidden) this.raf = requestAnimationFrame(this.tick);
  };

  private tick = (now: number) => {
    if (!this.running || document.hidden) return;
    const mode = this.mode, mouth = this.frame;
    const lively = !this.preference.matches, dt = this.before ? Math.min(100, now - this.before) : 16; this.before = now;
    if (mode !== this.lastMode) { this.lastMode = mode; this.since = now; }
    const eyeFrame = this.eyes.sample(now, mode, lively);
    const pose = this.head.sample(now, mode, frameOpenness(mouth), lively);
    // Ağız hedef kareye sıçramaz; komşu kareler karıştırılarak ~20 ms içinde yaklaşır
    let goal = frameOpenness(mouth) * 4;
    if (lively && mode === 'thinking' && goal === 0 && now - this.since > 350) goal = 0.3;   // söze hazırlanırken dudaklar hafif aralanır
    const ease = (ms: number) => lively ? 1 - Math.exp(-dt / ms) : 1;
    this.position += (goal - this.position) * ease(goal > this.position ? 19 : 23);
    this.shape += (frameShape(mouth) - this.shape) * ease(40);
    // Gülümseme konuşmayla birlikte değişir: cümle içinde hafif, duraklarda ve cümle sonunda belirgin; söz bitince yavaşça söner.
    if (frameOpenness(mouth) > 0) this.lastOpen = now;
    const smileGoal = lively ? speechSmile(now - this.lastOpen, mode === 'listening' ? 0.7 : 0, now) : 0;
    this.smile += (smileGoal - this.smile) * ease(smileGoal > this.smile ? 380 : 260);
    if (Math.abs(goal - this.position) < 0.01) this.position = goal;
    const mix = mouthMix(this.position, this.shape, this.smile);
    const eyes = eyeMix(eyeFrame, this.eyes.closure);
    const key = `${eyes.map(([id, weight]) => id + '@' + weight.toFixed(2)).join(',')}:${mix.map(([id, weight]) => id + '@' + weight.toFixed(2)).join(',')}:${eyeFrame}:${pose.x.toFixed(2)}:${pose.y.toFixed(2)}:${pose.rotate.toFixed(3)}:${pose.breath.toFixed(3)}:${pose.yaw.toFixed(2)}:${pose.brow.toFixed(2)}`;
    if (key !== this.drawn) { this.drawn = key; this.rig.render(this.ctx, { mouth: mix, eyes, brow: pose.brow }, pose); }
    if (eyeFrame !== this.lastEye) { this.lastEye = eyeFrame; this.onEye?.(eyeFrame); }
    this.raf = requestAnimationFrame(this.tick);
  };
}

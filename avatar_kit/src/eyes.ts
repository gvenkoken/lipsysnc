export const EYE_LABELS = ['Düz bakış', 'Hafif kapanma', 'Yarım kapalı', 'Kapalı', 'Sağa bakış', 'Sola bakış', 'Yukarı bakış', 'Hafif sağa', 'Hafif sola', 'Hafif aşağı'] as const;
// Konuşan insan birkaç saniyede bir göz kırpar; bakış çoğunlukla karşıdadır, arada küçük sıçramalar yapar.
export const EYE_TIMING = { blinkMin: 3400, blinkMax: 7400, blinkDuration: 260, gazeMin: 16000, gazeMax: 24000, microMin: 5500, microMax: 11500 } as const;

const ease = (t: number) => t * t * (3 - 2 * t);
/** İnsan kırpması: kapak hızla iner (75 ms), kısa süre kapalı kalır, daha yavaş açılır (140 ms). */
export function blinkClosure(elapsed: number) {
  if (elapsed < 0 || elapsed >= EYE_TIMING.blinkDuration) return 0;
  if (elapsed < 75) return ease(elapsed / 75);
  if (elapsed < 120) return 1;
  return 1 - ease((elapsed - 120) / 140);
}
const CLOSURE_FRAMES = [[1, 0], [2, 0.34], [3, 0.68], [4, 1]] as const;
/** Çizilecek göz kareleri ve ağırlıkları: kırpma sırasında komşu iki kapak karesi karıştırılır. */
export function eyeMix(frame: number, closure: number): [number, number][] {
  if (closure <= 0.01) return [[frame, 1]];
  const upper = Math.max(1, CLOSURE_FRAMES.findIndex(([, level]) => level >= closure)), [a, la] = CLOSURE_FRAMES[upper - 1], [b, lb] = CLOSURE_FRAMES[upper < 0 ? 3 : upper];
  const f = Math.max(0, Math.min(1, (closure - la) / (lb - la)));
  return f <= 0.02 ? [[a, 1]] : f >= 0.98 ? [[b, 1]] : [[a, 1 - f], [b, f]];
}

export class EyeMotion {
  private random: () => number;
  private initialized = false;
  private suspended = false;
  private nextBlink = 0;
  private blinkStarted: number | undefined;
  private nextGaze = 0;
  private gazeUntil = 0;
  private gazeFrame = 1;
  private lastGazeStart = -Infinity;
  private nextMicro = 0;
  /** Kırpmanın o anki kapanma oranı (0 açık … 1 kapalı); çizimde kareler arası yumuşak geçiş için. */
  closure = 0;
  private microUntil = 0;
  private microFrame = 1;
  private previousMode = '';
  private thinkingSince: number | undefined;
  private thoughtUsed = false;
  constructor(random = Math.random) { this.random = random; }
  reset(now: number) {
    this.initialized = true; this.suspended = false; this.blinkStarted = undefined; this.closure = 0;
    this.nextBlink = now + EYE_TIMING.blinkMin + this.random() * (EYE_TIMING.blinkMax - EYE_TIMING.blinkMin);
    this.nextGaze = now + EYE_TIMING.gazeMin + this.random() * (EYE_TIMING.gazeMax - EYE_TIMING.gazeMin);
    this.gazeUntil = 0; this.gazeFrame = 1; this.previousMode = ''; this.thinkingSince = undefined; this.thoughtUsed = false;
    this.lastGazeStart = -Infinity;
    this.nextMicro = now + EYE_TIMING.microMin + this.random() * (EYE_TIMING.microMax - EYE_TIMING.microMin); this.microUntil = 0; this.microFrame = 1;
  }
  sample(now: number, mode: string, enabled = true) {
    if (!enabled) { this.suspended = true; this.closure = 0; return 1; }
    if (!this.initialized || this.suspended) this.reset(now);
    if (mode !== this.previousMode) {
      this.thinkingSince = mode === 'thinking' ? now : undefined;
      this.thoughtUsed = false; this.previousMode = mode;
    }
    if (this.blinkStarted === undefined && now >= this.nextBlink) this.blinkStarted = now;
    if (this.blinkStarted !== undefined) {
      const elapsed = now - this.blinkStarted;
      if (elapsed < EYE_TIMING.blinkDuration) {
        this.closure = blinkClosure(elapsed);
        return this.closure < 0.17 ? (this.gazeUntil > now ? this.gazeFrame : 1) : this.closure < 0.51 ? 2 : this.closure < 0.84 ? 3 : 4;
      }
      this.closure = 0;
      this.blinkStarted = undefined;
      this.nextBlink = now + EYE_TIMING.blinkMin + this.random() * (EYE_TIMING.blinkMax - EYE_TIMING.blinkMin);
      this.microUntil = 0;                                        // kırpmadan sonra bakış merkeze döner
    }
    if (this.gazeUntil && now >= this.gazeUntil) { this.gazeUntil = 0; this.gazeFrame = 1; }
    const thoughtDue = this.thinkingSince !== undefined && now - this.thinkingSince >= 900 && !this.thoughtUsed && now - this.lastGazeStart >= EYE_TIMING.gazeMin;
    if (!this.gazeUntil && (now >= this.nextGaze || thoughtDue)) {
      this.gazeFrame = mode === 'thinking' ? 7 : this.random() < .5 ? 5 : 6;
      this.gazeUntil = now + 700 + this.random() * 400;
      this.lastGazeStart = now; this.thoughtUsed = true;
      this.nextGaze = now + EYE_TIMING.gazeMin + this.random() * (EYE_TIMING.gazeMax - EYE_TIMING.gazeMin);
    }
    if (this.gazeFrame !== 1) return this.gazeFrame;
    // Küçük bakış sıçramaları: göz hiçbir zaman uzun süre tam aynı noktada durmaz
    if (this.microUntil && now >= this.microUntil) this.microUntil = 0;
    if (!this.microUntil && now >= this.nextMicro) {
      this.microFrame = 8 + Math.min(2, Math.floor(this.random() * 3));
      this.microUntil = now + 350 + this.random() * 600;
      this.nextMicro = now + EYE_TIMING.microMin + this.random() * (EYE_TIMING.microMax - EYE_TIMING.microMin);
    }
    return this.microUntil ? this.microFrame : 1;
  }
}

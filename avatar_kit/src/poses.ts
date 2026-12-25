export const MAIN_MOUTH_LABELS = ['Kapalı', 'Çok hafif açık', 'Hafif açık', 'Orta açık', 'Açık'];

// The source IDs stay stable. Opening order is deliberately not filename order.
export const MOUTH_POSES = [
  { id: 1, position: 0, label: MAIN_MOUTH_LABELS[0] },
  { id: 6, position: 1 / 3, label: '01 → 02 · ilk ara' },
  { id: 7, position: 2 / 3, label: '01 → 02 · ikinci ara' },
  { id: 2, position: 1, label: MAIN_MOUTH_LABELS[1] },
  { id: 8, position: 1.5, label: '02 → 03 · ara' },
  { id: 3, position: 2, label: MAIN_MOUTH_LABELS[2] },
  { id: 9, position: 2 + 1 / 3, label: '03 → 04 · ilk ara' },
  { id: 10, position: 2 + 2 / 3, label: '03 → 04 · ikinci ara' },
  { id: 4, position: 3, label: MAIN_MOUTH_LABELS[3] },
  { id: 11, position: 3 + 1 / 3, label: '04 → 05 · ilk ara' },
  { id: 12, position: 3 + 2 / 3, label: '04 → 05 · ikinci ara' },
  { id: 5, position: 4, label: MAIN_MOUTH_LABELS[4] },
] as const;

export const INTERMEDIATE_MOUTH_POSES = MOUTH_POSES.filter(pose => pose.id > 5);
export const PREVIEW_SEQUENCE = [1, 2, 3, 4, 5, 4, 3, 2, 1, 1, 2, 4, 3, 5, 3, 2] as const;
export const mouthLabel = (id: number) => MOUTH_POSES.find(pose => pose.id === id)?.label ?? MAIN_MOUTH_LABELS[0];
const positionOf = (id: number) => MOUTH_POSES.find(pose => pose.id === id)?.position ?? 0;

export function mouthBetween(from: number, to: number, progress: number): number {
  const start = positionOf(from), end = positionOf(to);
  const position = start + (end - start) * Math.max(0, Math.min(1, progress));
  let closest = MOUTH_POSES[0] as typeof MOUTH_POSES[number];
  for (const pose of MOUTH_POSES) {
    if (Math.abs(pose.position - position) < Math.abs(closest.position - position)) closest = pose;
  }
  return closest.id;
}

// Sample the original clock; inserting poses never increases the loop length.
export function previewFrame(elapsedMs: number, intervalMs: number): number {
  const interval = Math.max(1, intervalMs), elapsed = Math.max(0, elapsedMs);
  const index = Math.floor(elapsed / interval) % PREVIEW_SEQUENCE.length;
  return mouthBetween(PREVIEW_SEQUENCE[index], PREVIEW_SEQUENCE[(index + 1) % PREVIEW_SEQUENCE.length], (elapsed % interval) / interval);
}

export type TimedMouthCue = { start: number; end: number; frame: number };

// Reach each speech target inside its own cue. Long jumps can skip poses to
// respect the audio clock, instead of queuing an animation behind the voice.
export function speechFrame(cues: readonly TimedMouthCue[], elapsed: number, anchor = 1): number {
  if (elapsed < 0) return anchor;
  const index = cues.findIndex(cue => elapsed >= cue.start && elapsed < cue.end);
  if (index < 0) return 1;
  const cue = cues[index], from = index === 0 ? anchor : cues[index - 1].frame;
  const duration = Math.min(.05, (cue.end - cue.start) * .65);
  return mouthBetween(from, cue.frame, duration > 0 ? (elapsed - cue.start) / duration : 1);
}

// Ağız şekli çeşitleri: aynı açıklığın yuvarlak (o, u) ve yayvan (e, i) hâli. Kimlik = açıklık kimliği + ofset.
export type MouthShape = -1 | 0 | 1;                         // −1 yuvarlak, 0 nötr, +1 yayvan
export const SHAPE_OFFSET = { round: 100, wide: 200 } as const;
export const baseFrame = (frame: number) => frame % 100;
export const shapedFrame = (frame: number, shape: MouthShape) => frame === 1 || shape === 0 ? frame : frame + (shape < 0 ? SHAPE_OFFSET.round : SHAPE_OFFSET.wide);
/** Karenin açıklığı, 0 (kapalı) … 1 (en açık). */
export const frameOpenness = (frame: number) => positionOf(baseFrame(frame)) / 4;

/** Sürekli açıklık/şekil değerini kareye çevirir; komşu kareler arasında titremeyi önlemek için eşikler çift yönlüdür. */
export class MouthQuantizer {
  private pose: typeof MOUTH_POSES[number] = MOUTH_POSES[0];
  private shape: MouthShape = 0;
  reset() { this.pose = MOUTH_POSES[0]; this.shape = 0; }
  frame(open: number, shape: number): number {
    const position = Math.max(0, Math.min(1, open)) * 4;
    if (Math.abs(position - this.pose.position) > 0.24) {
      let closest: typeof MOUTH_POSES[number] = MOUTH_POSES[0];
      for (const pose of MOUTH_POSES) if (Math.abs(pose.position - position) < Math.abs(closest.position - position)) closest = pose;
      this.pose = closest;
    }
    const enter = 0.34, leave = 0.16;
    if (this.shape === 0) this.shape = shape > enter ? 1 : shape < -enter ? -1 : 0;
    else if (shape * this.shape < leave) this.shape = shape * -this.shape > enter ? (-this.shape as MouthShape) : 0;
    return shapedFrame(this.pose.id, this.shape);
  }
}

const unit = (value: number) => Math.max(0, Math.min(1, value));
/**
 * Gülümseme hedefi (0…1): cümle içinde hafif, duraklarda ve cümle sonunda belirgin; söz bitince yavaşça söner.
 * quietMs: ağzın son açık olduğu andan beri geçen süre; rest: konuşma yokken ifadenin tabanı (dinlerken 0,7; boşta 0).
 */
export function speechSmile(quietMs: number, rest: number, now = 0): number {
  const talking = 1 - unit((quietMs - 120) / 260);             // konuşurken 1; ~0,4 sn sessizlikte 0
  const glow = 1 - unit((quietMs - 1400) / 1400);              // söz bittikten 1,4 sn sonra sönmeye başlar, 2,8 sn'de biter
  return Math.max(rest, glow * (0.7 - 0.46 * talking + 0.06 * talking * Math.sin(now / 1900)));
}

export const SMILE_OFFSET = 300;                             // gülümseyen ağız: açıklık kimliği + 300
export const SMILE_FRAME = 301;
export const frameShape = (frame: number): MouthShape => frame >= 200 && frame < 300 ? 1 : frame >= 100 && frame < 200 ? -1 : 0;
/** Sürekli ağız durumu -> karıştırılacak kareler ve ağırlıkları (toplam 1). Kareler arası geçiş böylece sıçramasız olur. */
export function mouthMix(position: number, shape: number, smile = 0): [number, number][] {
  const at = Math.max(0, Math.min(4, position)), s = Math.max(-1, Math.min(1, shape)), mix = new Map<number, number>();
  let upper = MOUTH_POSES.findIndex(pose => pose.position >= at); if (upper < 0) upper = MOUTH_POSES.length - 1;
  const b = MOUTH_POSES[upper], a = MOUTH_POSES[Math.max(0, upper - 1)];
  const f = b.position > a.position ? (at - a.position) / (b.position - a.position) : 1;
  const add = (id: number, weight: number) => { if (weight > 0) mix.set(id, (mix.get(id) ?? 0) + weight); };
  const grin = Math.max(0, Math.min(1, smile));                // gülümseme nötr payı alır; yuvarlak/yayvan şekil aynen kalır
  for (const [pose, weight] of [[a, 1 - f], [b, f]] as const) {
    add(pose.id, weight * (1 - Math.abs(s)) * (1 - grin));
    add(pose.id + SMILE_OFFSET, weight * (1 - Math.abs(s)) * grin);
    add(shapedFrame(pose.id, s < 0 ? -1 : 1), weight * Math.abs(s));
  }
  const kept = [...mix].filter(([, weight]) => weight > 0.004), total = kept.reduce((sum, [, weight]) => sum + weight, 0);
  return kept.map(([id, weight]) => [id, weight / total]);
}

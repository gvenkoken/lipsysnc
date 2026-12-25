// Baş ve gövdeye canlılık: nefes, yavaş salınım, konuşurken vurguya eşlik eden küçük baş hareketleri,
// dinlerken ara sıra onaylama. Değerler tuval pikseli (1122×1117) ve derecedir; hepsi küçük tutulur.
// yaw: yüzün ortasının yana kayması (px) — hafif sağa/sola dönüş hissi; pitch: yüzün ortasının dikey kayması (px, + = baş öne eğik);
// brow: kaş kaldırma 0…1
export type HeadPose = { x: number; y: number; rotate: number; breath: number; yaw: number; pitch: number; brow: number };
export const HEAD_LIMITS = { x: 10, up: 5, down: 9, rotate: 3, yaw: 9, pitch: 8 } as const;
export const REST_POSE: HeadPose = { x: 0, y: 0, rotate: 0, breath: 0, yaw: 0, pitch: 0, brow: 0 };

const TAU = Math.PI * 2;
const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(hi, v));
type Axis = { value: number; speed: number; goal: number };

export class HeadMotion {
  private random: () => number;
  private last: number | undefined;
  private x: Axis = { value: 0, speed: 0, goal: 0 };
  private y: Axis = { value: 0, speed: 0, goal: 0 };
  private r: Axis = { value: 0, speed: 0, goal: 0 };
  private w: Axis = { value: 0, speed: 0, goal: 0 };
  private p: Axis = { value: 0, speed: 0, goal: 0 };
  private brow = 0; private browGoal = 0; private browUntil = 0; private inhale = -Infinity;
  private nextShift = 0;
  private nodAt = Infinity;
  private mode = '';
  private fast = 0; private slow = 0; private emphasis = 0;
  constructor(random = Math.random) { this.random = random; }
  reset() { this.last = undefined; for (const a of [this.x, this.y, this.r, this.w, this.p]) { a.value = 0; a.speed = 0; a.goal = 0; } this.mode = ''; this.brow = this.browGoal = this.browUntil = 0; this.inhale = -Infinity; this.fast = this.slow = this.emphasis = 0; this.nodAt = Infinity; }

  /** open: ağzın o anki açıklığı (0…1). enabled=false: hareket yok (azaltılmış hareket tercihi). */
  sample(now: number, mode: string, open = 0, enabled = true): HeadPose {
    if (!enabled) { this.reset(); return REST_POSE; }
    if (this.last === undefined) { this.last = now; this.nextShift = now + 1500; }
    const dt = clamp(now - this.last, 0, 50) / 1000; this.last = now;
    const signed = () => this.random() * 2 - 1;
    if (mode !== this.mode) {
      this.mode = mode; this.nextShift = Math.min(this.nextShift, now + (mode === 'speaking' ? 120 : 500));
      this.nodAt = mode === 'listening' ? now + 2500 + this.random() * 3000 : Infinity;
      if (mode === 'thinking' || (mode === 'speaking' && now - this.inhale > 4000)) this.inhale = now;   // söze girmeden önce kısa nefes
    }
    if (now >= this.nextShift) {                                   // yeni duruş: konuşurken sık ve belirgin, beklerken seyrek ve küçük
      const lively = mode === 'speaking' ? 1 : mode === 'thinking' ? 0.8 : mode === 'listening' ? 0.55 : 0.35;
      this.r.goal = signed() * 2.5 * lively;
      this.x.goal = signed() * 2.4 * lively;
      this.y.goal = mode === 'thinking' ? -2.2 : signed() * 1.6 * lively;
      this.w.goal = this.x.goal * 0.45 + signed() * 4.6 * lively;   // kayma yönüne hafif dönüş
      this.p.goal = mode === 'thinking' ? -2.5 : signed() * 3.6 * lively;   // baş öne/arkaya eğilir
      this.nextShift = now + (mode === 'speaking' ? 900 + this.random() * 1500 : 3200 + this.random() * 3800);
    }
    // Vurgu: ağız hızla açıldığında baş hafifçe öne iner
    this.fast += (open - this.fast) * (1 - Math.exp(-dt / 0.11)); this.slow += (open - this.slow) * (1 - Math.exp(-dt / 0.7));
    const wanted = mode === 'speaking' ? clamp((this.fast - this.slow) * 2.2, 0, 1) : 0;
    this.emphasis += (wanted - this.emphasis) * (1 - Math.exp(-dt / 0.09));
    let nod = 0;                                                   // dinlerken çift onaylama
    if (now >= this.nodAt) {
      const u = (now - this.nodAt) / 900;
      if (u >= 1) this.nodAt = mode === 'listening' ? now + 5000 + this.random() * 5000 : Infinity;
      else nod = Math.sin(Math.PI * u) * Math.sin(TAU * u) ** 2 * 5;
    }
    const stiffness = mode === 'speaking' ? 5.5 : 4;                // kritik sönümlü yay: ani sıçrama olmaz, hareket süreklidir
    for (const a of [this.x, this.y, this.r, this.w, this.p]) {
      a.speed += (stiffness * stiffness * (a.goal - a.value) - 2 * stiffness * a.speed) * dt; a.value += a.speed * dt;
    }
    // Kaş: güçlü vurguda kısa süre kalkar; düşünürken hafif kalkık durur
    if (mode === 'speaking' && this.emphasis > 0.6 && now > this.browUntil + 2600) { this.browGoal = 0.25 + this.random() * 0.3; this.browUntil = now + 260 + this.random() * 420; }
    const browWanted = now < this.browUntil ? this.browGoal : mode === 'thinking' ? 0.35 : 0;
    this.brow += (browWanted - this.brow) * (1 - Math.exp(-dt / (browWanted > this.brow ? 0.09 : 0.22)));
    const u = (now - this.inhale) / 900, breathIn = u >= 0 && u < 1 ? Math.sin(Math.PI * u) ** 2 : 0;
    const t = now / 1000;
    const rotate = clamp(this.r.value + 0.55 * Math.sin(TAU * t / 7.3) + 0.3 * Math.sin(TAU * t / 11.9 + 1), -HEAD_LIMITS.rotate, HEAD_LIMITS.rotate);
    return {
      // Eğilme boynun üst ucundan olur: çizim ekseni daha aşağıda olduğundan baş ters yöne kaydırılır, çene boynun üstünde kalır
      x: clamp(this.x.value - 1.8 * rotate + 1.2 * Math.sin(TAU * t / 9.1 + 2), -HEAD_LIMITS.x, HEAD_LIMITS.x),
      y: clamp(this.y.value + 0.8 * Math.sin(TAU * t / 6.3) + 2.6 * this.emphasis + nod - 1.8 * breathIn, -HEAD_LIMITS.up, HEAD_LIMITS.down),
      rotate,
      breath: Math.min(1, 0.5 - 0.5 * Math.cos(TAU * t / 4.3) + 0.5 * breathIn),
      yaw: clamp(this.w.value + 1.5 * Math.sin(TAU * t / 8.2 + 0.7), -HEAD_LIMITS.yaw, HEAD_LIMITS.yaw),
      pitch: clamp(this.p.value + 1.1 * Math.sin(TAU * t / 5.4 + 1.3) + 3.4 * this.emphasis + nod * 0.6, -HEAD_LIMITS.pitch, HEAD_LIMITS.pitch),
      brow: clamp(this.brow, 0, 1),
    };
  }
}

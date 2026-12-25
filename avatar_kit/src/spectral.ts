// Sesten ağız şekli: genlik yerine sesin frekans içeriği okunur.
//  - Açıklık : 250–1000 Hz ağırlık merkezi (a yüksek, i/u düşük) × ses seviyesindeki düşüş (m, b, p'de dudak kapanır)
//  - Şekil   : 150–4000 Hz arası 12 bandın enerji dağılımından, kayıtlı cümlelerden öğrenilmiş ağırlıklarla
//              (o/ö/u/ü yuvarlak, e/i yayvan; avatar_rig/scripts/fit_shape.py). Ağırlıklar avatarın sesinin
//              (`ash`) iki kaynağından öğrenilir: yazılı sohbet (TTS) ve canlı konuşma (WebRTC).
//  - Tiz baskın sesler (s, ş, ç): dişler kapalıya yakın, hafif yayvan
// Eşikler `ash` sesiyle üretilmiş 30 Türkçe cümleden ve aynı sesin canlı kayıtlarından ölçülmüştür (scripts/lipsync-eval.mjs ile yeniden sınanır).

export type MouthTarget = { open: number; shape: number };   // open 0…1; shape −1 yuvarlak … +1 yayvan
export type Bands = { c1: number; shape: number; high: number };

// Öğrenilmiş şekil sınıflandırıcısı: satırlar yuvarlak, nötr, yayvan; son sütun sabit terim
const SHAPE_EDGES = [150, 300, 450, 600, 800, 1000, 1250, 1500, 1800, 2200, 2700, 3300, 4000];
const SHAPE_WEIGHTS = [
  [-0.163, 0.525, -0.211, -0.196, 0.272, 0.086, -0.053, -0.07, -0.106, -0.298, 0.332, -0.116, -0.126],
  [0.033, -0.357, 0.107, 0.1, 0.014, 0.29, 0.342, -0.176, -0.347, -0.064, 0.016, 0.041, 0.338],
  [0.131, -0.167, 0.104, 0.096, -0.286, -0.376, -0.289, 0.246, 0.453, 0.361, -0.347, 0.074, -0.212],
];
const SHAPE_GAIN = 3;

const clamp = (v: number, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v));
export const smoothstep = (v: number, lo: number, hi: number) => { const t = clamp((v - lo) / (hi - lo)); return t * t * (3 - 2 * t); };

/** AnalyserNode.getFloatFrequencyData çıktısından (dB) bant ölçümleri. */
export function bands(db: Float32Array, sampleRate: number): Bands {
  const hz = sampleRate / 2 / db.length;
  let f1 = 0, f1w = 0, top = 0, total = 0, band = 0, voiced = 0;
  const energy = new Array<number>(SHAPE_EDGES.length - 1).fill(0);
  const last = Math.min(db.length - 1, Math.floor(8000 / hz));
  for (let i = Math.ceil(100 / hz); i <= last; i++) {
    const f = i * hz, p = 10 ** (db[i] / 10);
    if (!Number.isFinite(p)) continue;
    total += p;
    if (f >= 250 && f < 1000) { f1 += p; f1w += p * f; }
    if (f >= SHAPE_EDGES[0] && f < SHAPE_EDGES[SHAPE_EDGES.length - 1]) { while (f >= SHAPE_EDGES[band + 1]) band++; energy[band] += p; voiced += p; }
    if (f >= 3500) top += p;
  }
  const logs = energy.map(value => Math.log10(value + 1e-4 * voiced + 1e-15)), mean = logs.reduce((a, b) => a + b, 0) / logs.length;
  const scores = SHAPE_WEIGHTS.map(row => row.reduce((sum, weight, k) => sum + weight * (k < logs.length ? logs[k] - mean : 1), 0));
  const peak = Math.max(...scores), odds = scores.map(score => Math.exp(score - peak)), all = odds[0] + odds[1] + odds[2];
  return { c1: f1 > 0 ? f1w / f1 : 0, shape: voiced > 0 ? clamp((odds[2] - odds[0]) / all * SHAPE_GAIN, -1, 1) : 0, high: total > 0 ? top / total : 0 };
}

export const SILENCE_RMS = 0.008;

/** Tek bir an için hedef ağız. relative: seviyenin son ~2 sn tepesine oranı; dip: son hecenin tepesine oranı. */
export function target(b: Bands, rms: number, relative: number, dip = 1): MouthTarget {
  if (rms < SILENCE_RMS) return { open: 0, shape: 0 };
  const vowel = clamp((b.c1 - 300) / (480 - 300));
  // Seviye düşüşü dudak kapanışıdır: hece içindeki ani çukur (m, b, p; ünsüz geçişleri) ağzı kapatır.
  // Genel seviye yalnızca çok kısık seste kısar: vurgusuz heceler de açılır (yoksa ağız yarı kapalı mırıldanır).
  const gate = smoothstep(relative, 0.08, 0.3) * smoothstep(dip, 0.46, 0.9);
  let open = (0.3 + 0.7 * vowel) * gate;
  let shape = b.shape * (1 - smoothstep(b.c1, 470, 530) * (b.shape < 0 ? 1 : 0.8));   // geniş açılan "a" nötrdür
  const hiss = smoothstep(b.high, 0.25, 0.6);
  open += (0.32 - open) * hiss; shape += (0.6 - shape) * hiss;
  return { open: clamp(open), shape: clamp(shape, -1, 1) };
}

/** Zaman içinde yumuşatma: açılış hızlı, kapanış biraz daha yavaş; şekil ünlüyü kaçırmayacak kadar çabuk değişir. */
export class MouthDynamics {
  private peak = 0; private local = 0;
  open = 0; shape = 0;
  reset() { this.peak = 0; this.local = 0; this.open = 0; this.shape = 0; }
  step(b: Bands, rms: number, dtMs: number): MouthTarget {
    const dt = clamp(dtMs, 1, 100);
    this.peak = Math.max(rms, this.peak * Math.exp(-dt / 1800));    // yakın geçmişin tepe seviyesi (~2 sn)
    this.local = Math.max(rms, this.local * Math.exp(-dt / 180));   // son hecenin tepesi
    const goal = target(b, rms, rms / Math.max(this.peak, 0.02), rms / Math.max(this.local, 0.02));
    // Açılış hızlı; hece içi küçük dalgalanmalar yavaş izlenir (ağız titremez), ama ses gerçekten kesilince dudaklar çabuk kapanır
    const rate = goal.open > this.open ? 28 : goal.open < 0.3 ? 28 : 80;   // ms
    this.open += (goal.open - this.open) * (1 - Math.exp(-dt / rate));
    // Ağız kapalıyken şekil taşınmaz; açıldıkça yeni sesin şekline yaklaşır
    const shapeGoal = goal.open > 0.05 ? goal.shape : 0;
    this.shape += (shapeGoal - this.shape) * (1 - Math.exp(-dt / 45));
    return { open: this.open, shape: this.shape };
  }
}

// Ağız sürücüsünü kayıtlı cümlelerle ölçer (ücretli API çağrısı yapmaz).
//   node --experimental-strip-types scripts/lipsync-eval.mjs
// Tarayıcıdaki AnalyserNode (fftSize 2048, Blackman, 48 kHz, 60 fps) taklit edilir.
import { readFileSync } from 'node:fs';
import { bands, MouthDynamics } from '../web/src/avatar/spectral.ts';

const DIR = new URL('../viseme_analysis/out_v2/calib/', import.meta.url);
const N = 2048, SR = 48000, FPS = 60, VOWELS = 'aeıioöuü';
const window = Float64Array.from({ length: N }, (_, i) => 0.42 - 0.5 * Math.cos(2 * Math.PI * i / N) + 0.08 * Math.cos(4 * Math.PI * i / N));

function readWav(name) {
  const b = readFileSync(new URL(name, DIR)); let p = 12, rate = 0;
  for (;;) {
    const id = b.toString('ascii', p, p + 4), size = b.readUInt32LE(p + 4);
    if (id === 'fmt ') rate = b.readUInt32LE(p + 12);
    if (id === 'data') { const x = new Float64Array(size / 2); for (let i = 0; i < x.length; i++) x[i] = b.readInt16LE(p + 8 + i * 2) / 32768; return { x, rate }; }
    p += 8 + size + (size & 1);
  }
}
function upsample2(x) { const y = new Float64Array(x.length * 2); for (let i = 0; i < x.length; i++) { y[2 * i] = x[i]; y[2 * i + 1] = (x[i] + (x[i + 1] ?? x[i])) / 2; } return y; }
function spectrumDb(x, end) {                                  // AnalyserNode.getFloatFrequencyData eşdeğeri
  const re = new Float64Array(N), im = new Float64Array(N);
  for (let i = 0; i < N; i++) re[i] = x[end - N + i] * window[i];
  for (let i = 1, j = 0; i < N; i++) { let bit = N >> 1; for (; j & bit; bit >>= 1) j ^= bit; j ^= bit; if (i < j) { const t = re[i]; re[i] = re[j]; re[j] = t; } }
  for (let len = 2; len <= N; len <<= 1) {
    const a = -2 * Math.PI / len;
    for (let i = 0; i < N; i += len) for (let k = 0; k < len / 2; k++) {
      const c = Math.cos(a * k), s = Math.sin(a * k), u = i + k, v = u + len / 2;
      const tr = re[v] * c - im[v] * s, ti = re[v] * s + im[v] * c;
      re[v] = re[u] - tr; im[v] = im[u] - ti; re[u] += tr; im[u] += ti;
    }
  }
  const db = new Float32Array(N / 2);
  for (let i = 0; i < N / 2; i++) db[i] = 20 * Math.log10(Math.hypot(re[i], im[i]) / N + 1e-30);
  return db;
}

const data = JSON.parse(readFileSync(new URL('dataset.json', DIR), 'utf8'));
const perLetter = new Map(); let frames = 0, speech = 0, changes = 0, closed = 0, wideOpen = 0, gestures = 0, oldGestures = 0;
// Ağız hareketi sayısı: en az 2 kademelik yön değişimi (hece hızı saniyede ~5–7'dir)
function swings(levels) { let n = 0, ext = levels[0], dir = 0; for (const v of levels) { if (dir >= 0 && v <= ext - 2) { n++; dir = -1; ext = v; } else if (dir <= 0 && v >= ext + 2) { n++; dir = 1; ext = v; } else if ((dir >= 0 && v > ext) || (dir <= 0 && v < ext)) ext = v; } return n; }
const quant = open => Math.round(open * 11);
for (const item of data.items) {
  const wav = readWav(item.wav); const x = wav.rate === 24000 ? upsample2(wav.x) : wav.x;
  const dyn = new MouthDynamics(), track = [], old = []; let last = 0, envelope = 0;
  for (let t = 0; t * SR / FPS < x.length; t++) {
    const end = Math.round(t * SR / FPS);
    if (end < N) { track.push({ open: 0, shape: 0 }); continue; }
    let power = 0; for (let i = end - 1024; i < end; i++) power += x[i] * x[i];
    const rms = Math.sqrt(power / 1024);
    envelope = envelope * .6 + Math.max(0, rms - .012) * .4; old.push(quant(Math.min(1, envelope * 6)));   // eski genlik sürücüsü
    const m = dyn.step(bands(spectrumDb(x, end), SR), rms, 1000 / FPS); track.push({ ...m });
    frames++; if (rms > 0.01) { speech++; if (m.open < 0.06) closed++; if (m.open > 0.8) wideOpen++; }
    const q = quant(m.open); if (q !== last) { changes++; last = q; }
  }
  gestures += swings(track.map(m => quant(m.open))); oldGestures += swings(old);
  for (const word of item.words) {
    const letters = [...word.word.toLocaleLowerCase('tr')].filter(c => /\p{L}/u.test(c));
    const weights = letters.map(c => VOWELS.includes(c) ? 1.5 : 1), total = weights.reduce((a, b) => a + b, 0); let at = word.start;
    letters.forEach((c, i) => {
      const span = (word.end - word.start) * weights[i] / total, mid = at + span / 2 + 0.03; at += span;   // +30 ms: yumuşatma gecikmesi
      const k = Math.round(mid * FPS), near = track.slice(Math.max(0, k - 4), k + 5), m = track[k]; if (!m) return;
      // Etiketler yaklaşık olduğundan ±65 ms içindeki uç değere de bakılır: ünlüde en açık, ünsüzde en kapalı an
      m.extreme = VOWELS.includes(c) ? Math.max(...near.map(n => n.open)) : Math.min(...near.map(n => n.open));
      if (!perLetter.has(c)) perLetter.set(c, []); perLetter.get(c).push(m);
    });
  }
}
const median = v => v.sort((a, b) => a - b)[v.length >> 1];
console.log('harf    n   açıklık   uç    şekil(−yuvarlak / +yayvan)');
for (const c of [...'aeıioöuü', ...'mbpnlrsşzfvktdy']) {
  const v = perLetter.get(c); if (!v || v.length < 4) continue;
  console.log(`  ${c}  ${String(v.length).padStart(4)}    ${median(v.map(m => m.open)).toFixed(2)}   ${median(v.map(m => m.extreme)).toFixed(2)}   ${median(v.map(m => m.shape)).toFixed(2).padStart(5)}`);
}
console.log(`\nkare ${frames} · konuşma %${(100 * speech / frames).toFixed(0)} · konuşurken kapalı %${(100 * closed / speech).toFixed(0)} · tam açık %${(100 * wideOpen / speech).toFixed(0)} · saniyede poz değişimi ${(changes / (frames / FPS)).toFixed(1)} · ağız hareketi/sn ${(gestures / (speech / FPS)).toFixed(1)} (eski genlik sürücüsü ${(oldGestures / (speech / FPS)).toFixed(1)})`);

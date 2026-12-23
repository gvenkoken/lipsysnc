import { test } from 'node:test';
import assert from 'node:assert/strict';
import { HeadMotion, HEAD_LIMITS } from '../src/avatar/head.ts';
import { avatarMode } from '../src/avatar/mode.ts';
import { MouthDynamics, bands, target } from '../src/avatar/spectral.ts';
import { MOUTH_POSES, MouthQuantizer, baseFrame, frameOpenness, frameShape, mouthMix, shapedFrame, speechSmile } from '../src/avatar/poses.ts';
import { letterShape, timeline } from '../src/avatar/speech.ts';

const seeded = (seed = 7) => () => (seed = (seed * 16807) % 2147483647) / 2147483647;
// Belirli frekanslarda tepe içeren yapay spektrum (dB), AnalyserNode çıktısı biçiminde
const spectrum = (peaks: [number, number][], rate = 48000, bins = 1024) => {
  const db = new Float32Array(bins).fill(-120), hz = rate / 2 / bins;
  for (const [f, level] of peaks) db[Math.round(f / hz)] = level;
  return db;
};

test('head stays within limits and never jumps, in every mode and across mode changes', () => {
  const head = new HeadMotion(seeded()), modes = ['idle', 'speaking', 'listening', 'thinking'];
  let previous = head.sample(0, 'idle', 0);
  for (let now = 16; now < 240000; now += 16) {
    const mode = modes[Math.floor(now / 7000) % modes.length], open = mode === 'speaking' ? Math.abs(Math.sin(now / 90)) : 0;
    const pose = head.sample(now, mode, open);
    assert.ok(Math.abs(pose.x) <= HEAD_LIMITS.x && pose.y >= -HEAD_LIMITS.up && pose.y <= HEAD_LIMITS.down && Math.abs(pose.rotate) <= HEAD_LIMITS.rotate);
    assert.ok(pose.breath >= 0 && pose.breath <= 1);
    assert.ok(Math.abs(pose.yaw) <= HEAD_LIMITS.yaw && Math.abs(pose.pitch) <= HEAD_LIMITS.pitch && Math.abs(pose.pitch - previous.pitch) < 0.5 && pose.brow >= 0 && pose.brow <= 1 && Math.abs(pose.yaw - previous.yaw) < 0.6 && Math.abs(pose.brow - previous.brow) < 0.2);
    assert.ok(Math.abs(pose.x - previous.x) < 0.6 && Math.abs(pose.y - previous.y) < 0.9 && Math.abs(pose.rotate - previous.rotate) < 0.2, `sıçrama @${now}`);
    previous = pose;
  }
});

test('head moves more while speaking than while idle, and not at all with reduced motion', () => {
  const travel = (mode: string) => { const head = new HeadMotion(seeded()); let sum = 0, last = head.sample(0, mode, 0).rotate; for (let now = 16; now < 60000; now += 16) { const r = head.sample(now, mode, mode === 'speaking' ? Math.abs(Math.sin(now / 90)) : 0).rotate; sum += Math.abs(r - last); last = r; } return sum; };
  assert.ok(travel('speaking') > travel('idle') * 1.5);
  const still = new HeadMotion(seeded());
  for (let now = 0; now < 5000; now += 16) assert.deepEqual(still.sample(now, 'speaking', 1, false), { x: 0, y: 0, rotate: 0, breath: 0, yaw: 0, pitch: 0, brow: 0 });
});

test('spectrum decides the mouth: open on "a", small on "i", round on "o/u", wide on "e/i", closed in silence and dips', () => {
  const a = bands(spectrum([[300, -30], [750, -26], [1200, -34], [2500, -60]]), 48000);
  const i = bands(spectrum([[280, -26], [2300, -38], [3000, -44]]), 48000);
  const u = bands(spectrum([[300, -26], [420, -30], [1000, -44], [2400, -70]]), 48000);
  const s = bands(spectrum([[5000, -30], [6500, -30], [300, -60]]), 48000);
  const A = target(a, 0.06, 1), I = target(i, 0.06, 1), U = target(u, 0.06, 1), S = target(s, 0.06, 1);
  assert.ok(A.open > 0.75 && I.open < 0.4 && U.open < 0.5);
  assert.ok(I.shape > 0.5 && U.shape < -0.5 && Math.abs(A.shape) < 0.3);
  assert.ok(S.open > 0.2 && S.open < 0.4 && S.shape > 0.3);        // s, ş: dudaklar aralık, dişler yakın
  assert.deepEqual(target(a, 0.001, 1), { open: 0, shape: 0 });
  assert.ok(target(a, 0.06, 1, 0.2).open < A.open * 0.4);          // hece içi çukur: dudak kapanışı
  assert.ok(target(a, 0.012, 0.06).open < 0.05);                   // genel seviyeye göre çok kısık
  assert.ok(target(a, 0.03, 0.4).open > 0.75);                     // vurgusuz hece de açılır
});

test('mouth dynamics open fast, ease down when the sound softens, and shut quickly in silence', () => {
  const a = bands(spectrum([[300, -30], [750, -26], [1200, -34]]), 48000), soft = bands(spectrum([[300, -26], [500, -28]]), 48000), dynamics = new MouthDynamics();
  let open = 0; for (let t = 0; t < 80; t += 16) open = dynamics.step(a, 0.06, 16).open;
  assert.ok(open > 0.75);
  for (let t = 0; t < 48; t += 16) open = dynamics.step(soft, 0.06, 16).open;   // ses sürüyor, daha kapalı bir sese geçiliyor
  assert.ok(open > 0.55 && open < 0.85);                                       // yumuşak iniş
  for (let t = 0; t < 80; t += 16) open = dynamics.step(a, 0, 16).open;         // ses kesildi
  assert.ok(open < 0.1);                                                       // dudaklar çabuk kapanır
  for (let t = 0; t < 600; t += 16) open = dynamics.step(a, 0, 16).open;
  assert.ok(open < 0.01);
});

test('smile follows the speech: light inside a sentence, fuller in pauses, fading after the last word', () => {
  assert.ok(speechSmile(0, 0) > 0.15 && speechSmile(0, 0) < 0.35);             // konuşurken hafif
  assert.ok(speechSmile(500, 0) > 0.65);                                       // durakta, cümle sonunda belirgin
  assert.ok(speechSmile(200, 0) > speechSmile(0, 0) && speechSmile(500, 0) > speechSmile(200, 0));
  assert.ok(speechSmile(2100, 0) < speechSmile(1400, 0) && speechSmile(3000, 0) === 0);   // söz bitince söner
  assert.equal(speechSmile(1e9, 0.7), 0.7);                                    // dinlerken taban ifade
  for (let quiet = 0; quiet < 4000; quiet += 50) for (const now of [0, 700, 2985]) { const value = speechSmile(quiet, 0, now); assert.ok(value >= 0 && value <= 0.8); }
});

test('quantizer covers every pose, ignores jitter, and keeps shape ids consistent', () => {
  const q = new MouthQuantizer(), seen = new Set<number>();
  for (let i = 0; i <= 400; i++) seen.add(q.frame(i / 400, 0));
  assert.deepEqual([...seen], MOUTH_POSES.map(pose => pose.id));
  q.reset(); const held = q.frame(0.5, 0);
  for (const wobble of [0.47, 0.53, 0.46, 0.54]) assert.equal(q.frame(wobble, 0), held);
  assert.equal(q.frame(0.5, 0.6), held + 200); assert.equal(q.frame(0.5, 0.3), held + 200); assert.equal(q.frame(0.5, 0.1), held);
  assert.equal(q.frame(0.5, -0.6), held + 100); assert.equal(q.frame(0.5, 0.6), held + 200);
  assert.equal(q.frame(0, 1), 1);                                  // kapalı ağzın tek şekli var
  assert.equal(baseFrame(205), 5); assert.equal(frameOpenness(105), 1); assert.equal(frameOpenness(1), 0); assert.equal(shapedFrame(3, -1), 103);
});

test('typed speech carries lip shape per letter', () => {
  assert.equal(letterShape('o'), -1); assert.equal(letterShape('Ü'), -1); assert.equal(letterShape('İ'), 1); assert.equal(letterShape('a'), 0); assert.equal(letterShape('m'), 0);
  assert.deepEqual(timeline('su').map(cue => cue.shape), [0, -1]);
});

test('mouth frames blend continuously: weights sum to one and neighbours cross-fade', () => {
  const sum = (mix: [number, number][]) => mix.reduce((total, [, weight]) => total + weight, 0);
  assert.deepEqual(mouthMix(0, 0), [[1, 1]]); assert.deepEqual(mouthMix(4, 0), [[5, 1]]); assert.deepEqual(mouthMix(4, -1), [[105, 1]]);
  const half = new Map(mouthMix(1.25, 0)); assert.ok(Math.abs(half.get(2)! - 0.5) < 1e-9 && Math.abs(half.get(8)! - 0.5) < 1e-9);
  const shaped = new Map(mouthMix(2, 0.5)); assert.ok(Math.abs(shaped.get(3)! - 0.5) < 1e-9 && Math.abs(shaped.get(203)! - 0.5) < 1e-9);
  for (let p = 0; p <= 4; p += 0.07) for (const s of [-1, -0.4, 0, 0.3, 1]) for (const smile of [0, 0.6]) {
    const mix = mouthMix(p, s, smile); assert.ok(Math.abs(sum(mix) - 1) < 1e-9 && mix.length <= 6 && mix.every(([, weight]) => weight > 0));
  }
  assert.deepEqual(mouthMix(0, 0, 1), [[301, 1]]);                 // kapalı ağız + gülümseme
  assert.deepEqual(mouthMix(2, 0, 1), [[303, 1]]);                 // açık ağız da gülümser
  const talk = new Map(mouthMix(2, -0.5, 0.5)); assert.ok(Math.abs(talk.get(103)! - 0.5) < 1e-9 && Math.abs(talk.get(3)! - 0.25) < 1e-9 && Math.abs(talk.get(303)! - 0.25) < 1e-9);   // yuvarlak şekil gülümsemeyle azalmaz
  assert.equal(frameShape(104), -1); assert.equal(frameShape(204), 1); assert.equal(frameShape(4), 0); assert.equal(frameShape(305), 0);
});

test('cümle arasındaki sessizlik konuşma durumunu bitirmez; ses yalnızca yanıtın kuyruğunu konuşma sayar', () => {
  assert.equal(avatarMode('speaking', false), 'speaking');    // cümle arası: oturum hâlâ "konuşuyor" diyor
  assert.equal(avatarMode('listening', true), 'speaking');    // "bitti" bildirimi geldi ama son hece hâlâ duyuluyor
  assert.equal(avatarMode('listening', false), 'listening');
  assert.equal(avatarMode('thinking', false), 'thinking');
  assert.equal(avatarMode('thinking', true), 'thinking');
  assert.equal(avatarMode('idle', true), 'speaking');         // canlı oturum yokken kayıt oynatma
  assert.equal(avatarMode('idle', false), 'idle');
});

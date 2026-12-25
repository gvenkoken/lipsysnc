import { test } from 'node:test';
import assert from 'node:assert/strict';
import { floatToPcm16, liveUrl, type MuseTalkClient, type UtteranceEvent } from '../src/musetalk/client.ts';
import { MuseTalkVoice, SpeechGate } from '../src/musetalk/voice.ts';
import { applyChoice, chatReady, choicesFor, DEFAULT_STATE, parseState, selection } from '../src/flow/flow.ts';
import { estimate, gpuPlan, DEFAULT_USAGE } from '../src/flow/cost.ts';

/** Sunucu yerine geçen istemci: gönderilenleri kaydeder, akış zamanını elle ilerletir. */
class FakeClient {
  sampleRate = 24000; ready = true; time = 0; sent: Int16Array[] = []; commands: string[] = [];
  callbacks: { onUtterance?: (event: UtteranceEvent) => void } = {};
  waits: { t: number; done: () => void }[] = [];
  sendPcm16(samples: Int16Array) { if (!this.ready) return false; this.sent.push(samples); return true; }
  flush() { this.commands.push('flush'); }
  interrupt() { this.commands.push('interrupt'); }
  at(t: number, done: () => void) { this.waits.push({ t, done }); this.advance(this.time); }
  advance(t: number) { this.time = t; const due = this.waits.filter(item => t >= item.t); this.waits = this.waits.filter(item => t < item.t); due.forEach(item => item.done()); }
  event(event: UtteranceEvent) { this.callbacks.onUtterance?.(event); }
  get samples() { return this.sent.reduce((sum, part) => sum + part.length, 0); }
}
const setup = () => { const client = new FakeClient(); const voice = new MuseTalkVoice(client as unknown as MuseTalkClient); const states: string[] = []; voice.onState = state => states.push(state); return { client, voice, states }; };
// 20 ms'lik dilimler (24 kHz'de 480 örnek): model konuşurken sesli, aralarda sessiz.
const loud = () => new Int16Array(480).fill(8000), hush = () => new Int16Array(480);
const feed = (voice: MuseTalkVoice, parts: (() => Int16Array)[]) => { for (const part of parts) voice.feed(part()); };
const times = (count: number, part: () => Int16Array) => Array.from({ length: count }, () => part);

test('PCM16 dönüşümü taşmaları kırpar; bağlantı adresi sayfanın origin\'ini kullanır', () => {
  assert.deepEqual([...floatToPcm16(new Float32Array([0, 1, -1, 2, -2, .5]))], [0, 32767, -32768, 32767, -32768, 16383]);
  assert.equal(liveUrl({ protocol: 'http:', host: '127.0.0.1:5176' }), 'ws://127.0.0.1:5176/api/musetalk/live?sr=24000');
  assert.equal(liveUrl({ protocol: 'https:', host: 'demo.example' }, 16000), 'wss://demo.example/api/musetalk/live?sr=16000');
});

test('ses kapısı: yalnızca model konuşurken açılır, ilk heceyi kırpmaz, yanıt bitince kısa sessizlikte kapanır', () => {
  const gate = new SpeechGate(24000, { preroll: 60, tail: 200, maxQuiet: 1200 });
  assert.deepEqual(gate.push(loud()), { opened: false, closed: false }, 'yanıt başlamadan gelen ses gönderilmez');
  gate.begin();
  for (let i = 0; i < 10; i++) assert.equal(gate.push(hush()).audio, undefined, 'sessizlik konuşma açmaz');
  const first = gate.push(loud());
  assert.equal(first.opened, true); assert.equal(first.audio!.length, 3 * 480, '60 ms öncesiyle birlikte gider'); assert.equal(first.audio![2 * 480], 8000);
  for (let i = 0; i < 30; i++) assert.equal(gate.push(hush()).closed, false, 'yanıt sürerken 0,6 sn\'lik durak konuşmayı bölmez');
  assert.equal(gate.push(loud()).audio!.length, 480);
  gate.end();
  for (let i = 0; i < 9; i++) assert.equal(gate.push(hush()).closed, false);
  assert.equal(gate.push(hush()).closed, true, '200 ms sessizlik: flush'); assert.equal(gate.active, false);
  assert.deepEqual(gate.push(loud()), { opened: false, closed: false }, 'yanıt bittikten sonra yeni yanıta kadar kapalı');
  // "Bitti" olayı gelmezse uzun sessizlik konuşmayı yine kapatır; yanıt sürüyorsa sıradaki ses yeni konuşma açar
  gate.begin(); gate.push(loud());
  for (let i = 0; i < 59; i++) assert.equal(gate.push(hush()).closed, false);
  assert.equal(gate.push(hush()).closed, true); assert.equal(gate.push(loud()).opened, true);
  gate.cut(); assert.equal(gate.active, false); assert.equal(gate.push(loud()).opened, false, 'söz kesildikten sonra yoldaki ses atılır');
});

test('ses kapısı: uzun yanıt cümle arası duraklardan bölünür; kısa konuşma ve kısa durak bölünmez', () => {
  const gate = new SpeechGate(24000, { splitAfter: 4000, splitPause: 240 });
  gate.begin(); gate.push(loud());
  for (let i = 0; i < 100; i++) gate.push(loud());                    // 2 sn konuşma
  for (let i = 0; i < 20; i++) assert.equal(gate.push(hush()).closed, false, 'kısa konuşmada 0,4 sn\'lik durak bölmez');
  for (let i = 0; i < 120; i++) gate.push(loud());                    // toplam > 4 sn
  for (let i = 0; i < 8; i++) assert.equal(gate.push(hush()).closed, false, '160 ms\'lik durak (virgül) bölmez');
  gate.push(loud());
  for (let i = 0; i < 11; i++) assert.equal(gate.push(hush()).closed, false);
  assert.equal(gate.push(hush()).closed, true, '240 ms\'lik durak: konuşma kapanır'); assert.equal(gate.active, false);
  for (let i = 0; i < 10; i++) assert.equal(gate.push(hush()).audio, undefined, 'durağın kalanı gönderilmez');
  const next = gate.push(loud()); assert.equal(next.opened, true, 'sıradaki cümle yeni konuşma açar'); assert.equal(next.audio!.length, 3 * 480);
  gate.end(); for (let i = 0; i < 9; i++) gate.push(hush()); assert.equal(gate.push(hush()).closed, true);
});

test('kısa yanıt tek konuşma olarak akar, uzun yanıt durakta bölünür; "konuşuyor" durumu video o ana geldiğinde başlar ve biter', () => {
  const { client, voice, states } = setup(); let mouth = 0; voice.onMouthStart = () => mouth++;
  feed(voice, times(5, loud)); assert.equal(client.samples, 0, 'model yanıtı başlamadan ses gitmez');
  voice.begin(); feed(voice, [hush, hush, loud, ...times(20, loud)]);
  assert.equal(client.samples, (3 + 20) * 480); assert.deepEqual(client.commands, []);
  client.event({ id: 1, state: 'started', stream_t: 2 }); assert.deepEqual(states, [], 'video henüz o ana gelmedi');
  client.advance(2.04); assert.deepEqual(states, ['speaking']); assert.equal(mouth, 1); assert.equal(voice.speaking, true);
  voice.end(); feed(voice, [loud, loud, ...times(10, hush)]);           // model bitirdi: yoldaki son ses de gider, sonra flush
  assert.deepEqual(client.commands, ['flush']); assert.equal(client.samples, (3 + 20 + 12) * 480);
  feed(voice, times(5, loud)); assert.equal(client.samples, (3 + 20 + 12) * 480);
  client.event({ id: 1, state: 'ended', stream_t: 3 }); assert.deepEqual(states, ['speaking']);
  client.advance(3); assert.deepEqual(states, ['speaking', 'idle']);
  // Sıradaki yanıt sıradaki numarayı alır; uzun yanıt durakta bölünür ve "konuşuyor" durumu cümle arasında değişmez
  voice.begin(); feed(voice, [...times(220, loud), ...times(12, hush), ...times(50, loud)]);
  assert.deepEqual(client.commands, ['flush', 'flush'], 'durakta ikinci konuşma kapandı, üçüncüsü açıldı');
  client.event({ id: 2, state: 'started', stream_t: 5 }); client.advance(5);
  assert.deepEqual(states, ['speaking', 'idle', 'speaking']); assert.equal(mouth, 2);
  client.event({ id: 2, state: 'ended', stream_t: 9.6 }); client.event({ id: 3, state: 'started', stream_t: 9.9 });
  client.advance(9.7); assert.deepEqual(states, ['speaking', 'idle', 'speaking'], 'cümle arasında durum titremez');
  // Uzun durak: ekrandaki konuşma bitse de model yanıtı sürdükçe durum değişmez
  feed(voice, [...times(220, loud), ...times(12, hush)]); client.event({ id: 3, state: 'ended', stream_t: 15 }); client.advance(15);
  assert.deepEqual(states, ['speaking', 'idle', 'speaking']); assert.deepEqual(client.commands, ['flush', 'flush', 'flush']);
  feed(voice, times(40, hush)); assert.deepEqual(states, ['speaking', 'idle', 'speaking']);
  voice.end(); assert.deepEqual(states, ['speaking', 'idle', 'speaking', 'idle'], 'model bitirince durum boşa döner');
  // Model yanıtın ortasında birkaç saniye susarsa durum değişmez; "bitti" olayı hiç gelmezse 15 sn sessizlikten sonra boşa döner
  voice.begin(); feed(voice, times(10, loud)); client.event({ id: 4, state: 'started', stream_t: 16 }); client.advance(16);
  feed(voice, times(60, hush)); client.event({ id: 4, state: 'ended', stream_t: 17.4 }); client.advance(17.4);
  feed(voice, times(250, hush)); assert.equal(voice.speaking, true); feed(voice, times(450, hush)); assert.equal(voice.speaking, false);
});

test('söz kesme sunucu kuyruğunu boşaltır, yoldaki sesi atar; sonraki yanıtın numarası kaymaz', () => {
  const { client, voice, states } = setup();
  voice.begin(); feed(voice, times(10, loud)); client.event({ id: 1, state: 'started', stream_t: 1 }); client.advance(1);
  const before = client.samples;
  voice.cut(); assert.deepEqual(client.commands, ['interrupt']); assert.deepEqual(states, ['speaking', 'idle']);
  feed(voice, times(10, loud)); assert.equal(client.samples, before, 'kesilen yanıttan kalan ses gönderilmez');
  client.event({ id: 1, state: 'ended', stream_t: 1.4, interrupted: true }); client.advance(2); assert.deepEqual(states, ['speaking', 'idle']);
  voice.cut(); assert.deepEqual(client.commands, ['interrupt'], 'boştayken kesme komutu gönderilmez');
  voice.begin(); feed(voice, times(3, loud)); client.event({ id: 2, state: 'started', stream_t: 4 }); client.advance(4);
  assert.deepEqual(states, ['speaking', 'idle', 'speaking']);
  // Model sesi bitirdikten sonra video hâlâ konuşurken de kesilebilir
  voice.end(); feed(voice, times(10, hush)); assert.deepEqual(client.commands, ['interrupt', 'flush']);
  voice.cut(); assert.deepEqual(client.commands, ['interrupt', 'flush', 'interrupt']); assert.equal(voice.speaking, false);
});

test('bağlantı koparsa bekleyen konuşma sonlanır ve durum takılmaz; yeni bağlantıda numaralar baştan başlar', () => {
  const { client, voice, states } = setup();
  voice.begin(); feed(voice, times(10, loud)); client.event({ id: 1, state: 'started', stream_t: 1 }); client.advance(1);
  assert.equal(voice.speaking, true);
  client.ready = false; voice.reset();                                // bağlantı koptu
  assert.equal(voice.speaking, false); assert.deepEqual(states, ['speaking', 'idle']); assert.deepEqual(client.commands, []);
  const before = client.samples; feed(voice, times(10, loud)); assert.equal(client.samples, before, 'yarım kalan yanıt yeniden bağlanınca ortasından başlamaz');
  client.event({ id: 1, state: 'ended', stream_t: 2 }); client.advance(2); assert.deepEqual(states, ['speaking', 'idle']);
  // Avatar bağlı değilken gelen yanıt gönderilmez (metin olarak görünür), numara da harcanmaz
  voice.begin(); feed(voice, times(5, loud)); voice.end(); feed(voice, times(10, hush));
  assert.equal(client.samples, before); assert.deepEqual(client.commands, []);
  client.ready = true;                                                // yeniden bağlandı: sunucu 1'den sayar
  voice.begin(); feed(voice, times(5, loud)); client.event({ id: 1, state: 'started', stream_t: .5 }); client.advance(2.5);
  assert.deepEqual(states, ['speaking', 'idle', 'speaking']);
});

test('Musetalk panoda OpenAI Realtime ile çalışır; maliyet GPU sunucusu + Realtime', () => {
  assert.equal(chatReady('musetalk', DEFAULT_STATE), true);
  assert.deepEqual(choicesFor('musetalk', DEFAULT_STATE), { stt: 'realtime', llm: 'realtime', tts: 'realtime' });
  const chosen = selection('tts', 'musetalk', choicesFor('musetalk', DEFAULT_STATE));
  assert.deepEqual([chosen.option.label, chosen.option.wired, chosen.locked], ['OpenAI Realtime', true, false]);
  const separate = applyChoice(DEFAULT_STATE, 'musetalk', 'tts', 'openai');
  assert.deepEqual(separate.musetalk, { stt: 'openai', llm: 'openai', tts: 'openai' }); assert.equal(chatReady('musetalk', separate), false, 'ayrı STT/LLM/TTS zinciri Musetalk\'a bağlı değil');
  assert.deepEqual(separate.video, DEFAULT_STATE.video, 'Custom zinciri etkilenmez'); assert.deepEqual(separate.local, DEFAULT_STATE.local);
  assert.deepEqual(parseState('{"video":{"stt":"azure","llm":"openai","tts":"openai"}}').musetalk, DEFAULT_STATE.musetalk, 'eski kayıtta Musetalk varsayılanla açılır');
  const cost = estimate('musetalk', DEFAULT_STATE.musetalk, DEFAULT_USAGE);
  assert.deepEqual(cost.parts.map(part => part.label), ['Musetalk GPU sunucusu', 'OpenAI Realtime']);
  // GPU dakikalık kiralanmaz: 30.000 dk ÷ 176 saat = ortalama 2,84 eş zamanlı oturum → en yoğun an için 9 sunucu
  assert.deepEqual([gpuPlan(30000).servers, gpuPlan(0).servers, gpuPlan(6e6).servers], [9, 1, 1705]);
  assert.ok(Math.abs(cost.parts[0].monthly - 9 * (176 * .615 + 9.6)) < 1e-6);
  assert.match(cost.parts[0].basis, /^9 sunucu × \(176 saat × \$0,615 \+ \$9,60 disk\)/);
  assert.equal(cost.parts[1].perMinute, estimate('local', DEFAULT_STATE.local, DEFAULT_USAGE).parts[1].perMinute, 'Çizim avatarla aynı Realtime kalemi');
});

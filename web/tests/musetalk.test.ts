import { test } from 'node:test';
import assert from 'node:assert/strict';
import { floatToPcm16, liveUrl, type MuseTalkClient, type UtteranceEvent } from '../src/musetalk/client.ts';
import { MuseTalkPlayer } from '../src/musetalk/player.ts';
import { chatReady, choicesFor, DEFAULT_STATE, selection } from '../src/flow/flow.ts';
import { estimate, DEFAULT_USAGE } from '../src/flow/cost.ts';

/** Sunucu yerine geçen istemci: gönderilenleri kaydeder, akış zamanını elle ilerletir. */
class FakeClient {
  sampleRate = 24000; ready = true; time = 0; sent: Int16Array[] = []; commands: string[] = [];
  callbacks: { onUtterance?: (event: UtteranceEvent) => void } = {};
  waits: { t: number; done: () => void }[] = [];
  sendPcm16(samples: Int16Array) { if (!this.ready) return false; this.sent.push(samples); return true; }
  flush() { this.commands.push('flush'); }
  interrupt() { this.commands.push('interrupt'); }
  resume() {}
  at(t: number, done: () => void) { this.waits.push({ t, done }); this.advance(this.time); }
  advance(t: number) { this.time = t; const due = this.waits.filter(item => t >= item.t); this.waits = this.waits.filter(item => t < item.t); due.forEach(item => item.done()); }
  event(event: UtteranceEvent) { this.callbacks.onUtterance?.(event); }
}
const audio = (seconds: number, rate = 24000) => {
  const data = new Float32Array(Math.round(seconds * rate)).fill(.25);
  return { sampleRate: rate, numberOfChannels: 1, duration: seconds, length: data.length, getChannelData: () => data } as unknown as AudioBuffer;
};
const setup = () => { const client = new FakeClient(); const player = new MuseTalkPlayer(client as unknown as MuseTalkClient); return { client, player }; };
const tick = () => new Promise(resolve => setTimeout(resolve, 0));

test('PCM16 dönüşümü taşmaları kırpar; bağlantı adresi sayfanın origin\'ini kullanır', () => {
  assert.deepEqual([...floatToPcm16(new Float32Array([0, 1, -1, 2, -2, .5]))], [0, 32767, -32768, 32767, -32768, 16383]);
  assert.equal(liveUrl({ protocol: 'http:', host: '127.0.0.1:5176' }), 'ws://127.0.0.1:5176/api/musetalk/live?sr=24000');
  assert.equal(liveUrl({ protocol: 'https:', host: 'demo.example' }, 16000), 'wss://demo.example/api/musetalk/live?sr=16000');
});

test('her cümle sırayla tek konuşma olarak gider; metin ağız ekranda oynamaya başlayınca görünür, söz video sonunda çözülür', async () => {
  const { client, player } = setup();
  const states: string[] = [], shown: string[] = []; let mouth = 0;
  player.onState = state => states.push(state); player.onMouthStart = () => mouth++;
  let firstDone = false, secondDone = false;
  const first = player.play(audio(1), [], () => shown.push('bir')).then(() => { firstDone = true; });
  const second = player.play(audio(.5), [], () => shown.push('iki')).then(() => { secondDone = true; });
  await tick();
  assert.equal(client.sent.length, 2); assert.equal(client.sent[0].length, 24000); assert.deepEqual(client.commands, ['flush', 'flush']);
  assert.equal(player.speaking, true);
  client.event({ id: 1, state: 'started', stream_t: 2 }); client.event({ id: 1, state: 'ended', stream_t: 3 });
  client.event({ id: 2, state: 'started', stream_t: 3 }); client.event({ id: 2, state: 'ended', stream_t: 3.5 });
  assert.deepEqual(shown, [], 'video henüz o ana gelmedi');
  client.advance(2.04); assert.deepEqual(shown, ['bir']); assert.deepEqual(states, ['speaking']); assert.equal(mouth, 1);
  client.advance(3.0); await tick(); assert.equal(firstDone, true); assert.deepEqual(shown, ['bir', 'iki']); assert.equal(secondDone, false);
  client.advance(3.5); await Promise.all([first, second]);
  assert.deepEqual(states, ['speaking', 'idle']); assert.equal(player.speaking, false);
});

test('söz kesme sunucu kuyruğunu boşaltır ve bekleyen sözleri çözer; sonraki konuşmanın numarası kaymaz', async () => {
  const { client, player } = setup();
  const pending = player.play(audio(1), []);
  await tick(); player.stop(); await pending;
  assert.deepEqual(client.commands, ['flush', 'interrupt']); assert.equal(player.speaking, false);
  client.event({ id: 1, state: 'ended', stream_t: 1, interrupted: true }); // geç gelen olay yok sayılır
  let shown = false; const next = player.play(audio(.2), [], () => { shown = true; });
  await tick(); client.event({ id: 2, state: 'started', stream_t: 4 }); client.event({ id: 2, state: 'ended', stream_t: 4.2 });
  client.advance(5); await next; assert.equal(shown, true);
  player.stop(); assert.deepEqual(client.commands, ['flush', 'interrupt', 'flush'], 'boştayken kesme komutu gönderilmez');
});

test('bağlantı yokken yanıt metin olarak görünür ve beklemez', async () => {
  const { client, player } = setup(); client.ready = false;
  let shown = false; await player.play(audio(.3), [], () => { shown = true; });
  assert.equal(shown, true); assert.equal(client.sent.length, 0); assert.equal(player.speaking, false);
});

test('Musetalk panoda OpenAI zinciriyle çalışır ve GPU sunucusu maliyete eklenir', () => {
  assert.equal(chatReady('musetalk', DEFAULT_STATE), true);
  assert.deepEqual(choicesFor('musetalk', DEFAULT_STATE), DEFAULT_STATE.video, 'Custom ile aynı zincir');
  assert.equal(selection('tts', 'musetalk', choicesFor('musetalk', DEFAULT_STATE)).option.label, 'OpenAI');
  const cost = estimate('musetalk', DEFAULT_STATE.video, DEFAULT_USAGE);
  assert.equal(cost.parts[0].label, 'Musetalk GPU sunucusu'); assert.ok(Math.abs(cost.parts[0].perMinute - .615 / 60) < 1e-9);
  assert.deepEqual(cost.parts.map(part => part.role), ['avatar', 'stt', 'llm', 'tts']);
});

test('akışla oynatma: ses geldikçe aktarılır, bölünmüş örnek birleştirilir, cümle sonunda flush gider; söz kesilince aktarım durur', async () => {
  const { client, player } = setup();
  const feed = (chunks: number[][]) => new ReadableStream<Uint8Array>({ start(controller) { for (const chunk of chunks) controller.enqueue(new Uint8Array(chunk)); controller.close(); } });
  assert.equal(player.streamRate, 24000);
  const shown: string[] = []; let finished = false;
  const speech = player.stream(feed([[1, 0, 2], [0, 3, 0], []]), () => shown.push('bir'));
  void speech.done.then(() => { finished = true; });
  await speech.sent;
  assert.deepEqual(client.sent.map(samples => [...samples]), [[1], [2, 3]]);       // tek kalan bayt sonraki parçayla birleşir
  assert.deepEqual(client.commands, ['flush']); assert.ok(player.speaking);
  client.event({ id: 1, state: 'started', stream_t: 1 }); client.advance(1); assert.deepEqual(shown, ['bir']);
  client.event({ id: 1, state: 'ended', stream_t: 2 }); client.advance(2); await tick(); assert.ok(finished && !player.speaking);
  // Boş ses: sunucuda konuşma açılmaz, sıra numarası kaymaz
  let empty = false; const none = player.stream(feed([]), () => { empty = true; }); await none.sent; await none.done; assert.ok(empty);
  const next = player.stream(feed([[5, 0]]), () => shown.push('iki')); await next.sent;
  client.event({ id: 2, state: 'started', stream_t: 3 }); client.advance(3); assert.deepEqual(shown, ['bir', 'iki']);
  // Söz kesme: süren aktarım yeni ses göndermez
  let push!: (bytes: number[]) => void;
  const slow = player.stream(new ReadableStream<Uint8Array>({ start(controller) { push = bytes => controller.enqueue(new Uint8Array(bytes)); } }));
  push([7, 0]); await tick(); const before = client.sent.length;
  player.stop(); push([8, 0]); await slow.sent; await slow.done; await next.done;
  assert.equal(client.sent.length, before); assert.equal(client.commands.at(-1), 'interrupt');
});

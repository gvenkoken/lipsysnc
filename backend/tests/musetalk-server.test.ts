import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import WebSocket, { WebSocketServer } from 'ws';
import { createMuseTalkHandler, serviceSocketUrl } from '../src/musetalk.ts';

const wait = async (predicate: () => boolean) => { const end = Date.now() + 2500; while (!predicate()) { if (Date.now() > end) throw new Error('Timed out'); await new Promise(resolve => setTimeout(resolve, 5)); } };

/** Gerçek bir WebSocket sunucusu MuseTalk servisinin yerine geçer. */
async function service() {
  const received: { binary: boolean; data: Buffer }[] = [], urls: string[] = [];
  const wss = new WebSocketServer({ port: 0, host: '127.0.0.1' });
  await new Promise<void>(resolve => wss.once('listening', resolve));
  const sockets: WebSocket[] = [];
  wss.on('connection', (socket, req) => {
    urls.push(req.url ?? ''); sockets.push(socket);
    socket.send(JSON.stringify({ type: 'init', mime: 'video/mp4; codecs="avc1.4D4028, mp4a.40.2"', width: 1086, height: 1448, fps: 25 }));
    socket.send(Buffer.from('ftypmoov'), { binary: true });
    socket.on('message', (data, binary) => received.push({ binary, data: Buffer.from(data as Buffer) }));
  });
  const port = (wss.address() as { port: number }).port;
  return { url: `http://127.0.0.1:${port}`, received, urls, sockets, close: () => new Promise<void>(resolve => { sockets.forEach(s => s.terminate()); wss.close(() => resolve()); }) };
}

async function backend(url: string, healthy = true) {
  const relay = createMuseTalkHandler({ getConfig: () => ({ url }), health: async () => healthy ? { ok: true, busy: false, avatar: 'man_P10', width: 1086, height: 1448, fps: 25 } : null });
  const app = createServer((req, res) => relay.handler(req, res, () => { res.writeHead(404); res.end(); }));
  relay.attach(app); await new Promise<void>(resolve => app.listen(0, '127.0.0.1', resolve));
  const origin = `http://127.0.0.1:${(app.address() as { port: number }).port}`;
  const clients: WebSocket[] = [];
  const connect = async (query = '?sr=24000', from = origin) => {
    const socket = new WebSocket(origin.replace('http:', 'ws:') + '/api/musetalk/live' + query, { origin: from }); clients.push(socket);
    const messages: Record<string, unknown>[] = [], binary: Buffer[] = [];
    socket.on('message', (data, isBinary) => { if (isBinary) binary.push(Buffer.from(data as Buffer)); else messages.push(JSON.parse(data.toString())); });
    socket.on('error', () => {});
    return { socket, messages, binary, opened: new Promise<void>(resolve => socket.once('open', () => resolve())) };
  };
  return { origin, connect, close: async () => { clients.forEach(c => c.terminate()); relay.dispose(); await new Promise<void>(resolve => app.close(() => resolve())); } };
}

test('servis adresi ws adresine çevrilir; geçersiz adres reddedilir', () => {
  assert.equal(serviceSocketUrl('http://127.0.0.1:8765', 24000), 'ws://127.0.0.1:8765/ws?sr=24000');
  assert.equal(serviceSocketUrl('https://avatar.example/base/', 16000), 'wss://avatar.example/base/ws?sr=16000');
  assert.equal(serviceSocketUrl('ftp://x', 24000), null); assert.equal(serviceSocketUrl('not a url', 24000), null);
});

test('durum: servis adresini açığa vermeden ulaşılabilirliği bildirir', async () => {
  for (const healthy of [true, false]) {
    const app = await backend('http://10.1.2.3:8765', healthy);
    try {
      const body = await (await fetch(app.origin + '/api/musetalk/status')).json();
      assert.equal(body.reachable, healthy); assert.ok(!JSON.stringify(body).includes('10.1.2.3'));
      if (healthy) assert.equal(body.avatar, 'man_P10');
    } finally { await app.close(); }
  }
});

test('ses ve komutlar servise, video ve olaylar tarayıcıya aktarılır; bilinmeyen komutlar süzülür', async () => {
  const svc = await service(); const app = await backend(svc.url);
  try {
    const client = await app.connect(); await client.opened;
    await wait(() => client.messages.length > 0 && client.binary.length > 0);
    assert.equal(client.messages[0].type, 'init'); assert.equal(client.binary[0].toString(), 'ftypmoov');
    assert.deepEqual(svc.urls, ['/ws?sr=24000']);
    client.socket.send(Buffer.from(new Int16Array([1, 2, 3]).buffer), { binary: true });
    client.socket.send(JSON.stringify({ type: 'flush' }));
    client.socket.send(JSON.stringify({ type: 'shutdown', extra: 'x' }));
    client.socket.send(JSON.stringify({ type: 'interrupt', extra: 'x' }));
    await wait(() => svc.received.length >= 3);
    assert.equal(svc.received[0].binary, true); assert.equal(svc.received[0].data.length, 6);
    assert.deepEqual(svc.received.slice(1).map(item => JSON.parse(item.data.toString())), [{ type: 'flush' }, { type: 'interrupt' }]);
    svc.sockets[0].send(JSON.stringify({ type: 'utterance', id: 1, state: 'started', stream_t: 2.3 }));
    await wait(() => client.messages.some(message => message.type === 'utterance'));
  } finally { await app.close(); await svc.close(); }
});

test('yabancı origin, desteklenmeyen hız, tek sayıda bayt ve ikinci sekme reddedilir; servis kapanınca tarayıcıya bildirilir', async () => {
  const svc = await service(); const app = await backend(svc.url);
  try {
    const foreign = await new Promise<number>((resolve, reject) => {
      const socket = new WebSocket(app.origin.replace('http:', 'ws:') + '/api/musetalk/live', { origin: 'https://foreign.example' });
      socket.on('error', () => {}); socket.on('open', () => reject(new Error('Foreign origin accepted')));
      socket.on('unexpected-response', (_req, response) => { resolve(response.statusCode!); response.destroy(); socket.terminate(); });
    });
    assert.equal(foreign, 403);
    const badRate = await app.connect('?sr=44100'); await wait(() => badRate.messages.length > 0);
    assert.equal(badRate.messages[0].code, 'sample_rate'); await wait(() => badRate.socket.readyState === WebSocket.CLOSED);
    const first = await app.connect(); await first.opened; await wait(() => first.binary.length > 0);
    const second = await app.connect(); await wait(() => second.messages.length > 0);
    assert.equal(second.messages[0].code, 'busy');
    first.socket.send(Buffer.from([1, 2, 3]), { binary: true });
    await wait(() => first.messages.some(message => message.code === 'invalid_audio'));
    const again = await app.connect(); await again.opened; await wait(() => again.binary.length > 0);
    svc.sockets.at(-1)!.close();
    await wait(() => again.messages.some(message => message.code === 'upstream_closed'));
  } finally { await app.close(); await svc.close(); }
});

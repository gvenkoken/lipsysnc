// Musetalk avatar: kendi GPU sunucumuzdaki (Azure T4) MuseTalk canlı avatar servisine WebSocket aktarımı.
// Tarayıcı TTS sesini (PCM16) gönderir; servis dudak senkronlu videoyu, sesi içine gömülü fMP4 olarak geri yollar.
// Servis adresi yalnızca backend'de durur (MUSETALK_URL); tarayıcı yalnızca /api/musetalk/live adresini bilir.
import type { IncomingMessage, ServerResponse } from 'node:http';
import type { EventEmitter } from 'node:events';
import type { Duplex } from 'node:stream';
import WebSocket, { WebSocketServer } from 'ws';

export type MuseTalkConfig = { url: string };
/** Geliştirmede servis SSH tüneliyle bu adrese gelir: ssh -N -L 8765:127.0.0.1:8765 azureuser@<vm>. */
export const MUSETALK_DEFAULT_URL = 'http://127.0.0.1:8765';
export const MUSETALK_SAMPLE_RATES = [16000, 24000, 48000];
const MAX_AUDIO_BYTES = 2 * 1024 * 1024;       // tek mesajda en çok ~40 sn 24 kHz ses
const MAX_VIDEO_BUFFER = 16 * 1024 * 1024;     // tarayıcı yavaşsa oturum kapanır

type Health = { ok?: boolean; busy?: boolean; avatar?: string; width?: number; height?: number; fps?: number };
type Options = { getConfig: () => MuseTalkConfig; connect?: (url: string) => WebSocket; health?: (url: string) => Promise<Health | null> };

const sameOrigin = (req: IncomingMessage) => {
  try { const origin = new URL(req.headers.origin ?? ''); return origin.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(origin.hostname) && origin.host === req.headers.host; }
  catch { return false; }
};
/** http(s)://host:port → ws(s)://host:port/ws?sr=… ; geçersiz adreste null. */
export function serviceSocketUrl(base: string, sampleRate: number) {
  try {
    const url = new URL(base);
    if (!['http:', 'https:', 'ws:', 'wss:'].includes(url.protocol)) return null;
    url.protocol = url.protocol === 'https:' || url.protocol === 'wss:' ? 'wss:' : 'ws:';
    url.pathname = url.pathname.replace(/\/+$/, '') + '/ws'; url.search = `?sr=${sampleRate}`;
    return url.toString();
  } catch { return null; }
}
const healthUrl = (base: string) => { try { const url = new URL(base); url.pathname = url.pathname.replace(/\/+$/, '') + '/health'; url.search = ''; return url.toString(); } catch { return null; } };

export function createMuseTalkHandler(options: Options) {
  const sockets = new WebSocketServer({ noServer: true, maxPayload: MAX_AUDIO_BYTES });
  const active = new Set<() => void>();
  const connect = options.connect ?? (url => new WebSocket(url, { maxPayload: 8 * 1024 * 1024, handshakeTimeout: 10000 }));
  const health = options.health ?? (async url => {
    const target = healthUrl(url); if (!target) return null;
    try { const response = await fetch(target, { signal: AbortSignal.timeout(2500) }); return response.ok ? await response.json() as Health : null; }
    catch { return null; }
  });
  const json = (res: ServerResponse, code: number, body: unknown) => { res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }); res.end(JSON.stringify(body)); };
  const handler = (req: IncomingMessage, res: ServerResponse, next: () => void) => {
    const path = req.url?.split('?')[0];
    if (!path?.startsWith('/api/musetalk/')) { next(); return; }
    if (path === '/api/musetalk/status' && req.method === 'GET') {
      // Servis adresi yanıtta yer almaz; yalnızca ulaşılabilirlik ve avatar bilgisi döner.
      void health(options.getConfig().url).then(value => json(res, 200, value?.ok
        ? { reachable: true, busy: !!value.busy || active.size > 0, avatar: value.avatar ?? '', width: value.width ?? 0, height: value.height ?? 0, fps: value.fps ?? 25 }
        : { reachable: false, busy: false }));
      return;
    }
    json(res, 404, { error: 'Bulunamadı.' });
  };

  sockets.on('connection', (client, req) => {
    let upstream: WebSocket | undefined, ended = false;
    const send = (event: object) => { if (client.readyState === WebSocket.OPEN) client.send(JSON.stringify(event)); };
    const stop = () => {
      if (ended) return; ended = true; active.delete(stop);
      if (upstream) { if (upstream.readyState === WebSocket.CONNECTING) upstream.terminate(); else upstream.close(); }
      if (client.readyState === WebSocket.OPEN) client.close(1000, 'Session ended');
    };
    const fail = (code: string, message: string) => { send({ type: 'error', code, message }); stop(); };
    active.add(stop);
    if (active.size > 1) { fail('busy', 'Musetalk avatarı başka bir sekmede açık. Önce onu kapatın.'); return; }
    client.on('close', stop); client.on('error', stop);
    const rate = Number(new URL(req.url ?? '', 'http://localhost').searchParams.get('sr') ?? 24000);
    if (!MUSETALK_SAMPLE_RATES.includes(rate)) { fail('sample_rate', 'Ses örnekleme hızı desteklenmiyor.'); return; }
    const target = serviceSocketUrl(options.getConfig().url, rate);
    if (!target) { fail('not_configured', 'MUSETALK_URL geçersiz. backend/.env.local dosyasını kontrol edin.'); return; }

    client.on('message', (data, binary) => {
      if (upstream?.readyState !== WebSocket.OPEN) return;
      if (binary) {
        const buffer = Buffer.from(data as Buffer);
        if (!buffer.length || buffer.length % 2) { fail('invalid_audio', 'Ses biçimi geçersiz (PCM16 bekleniyor).'); return; }
        upstream.send(buffer, { binary: true }); return;
      }
      // Yalnızca bilinen komutlar aktarılır.
      try {
        const event = JSON.parse(data.toString()) as { type?: unknown; t?: unknown };
        if (event.type === 'flush' || event.type === 'interrupt') upstream.send(JSON.stringify({ type: event.type }));
        else if (event.type === 'ping') upstream.send(JSON.stringify({ type: 'ping', t: typeof event.t === 'number' ? event.t : 0 }));
      } catch { fail('invalid_message', 'Musetalk isteği okunamadı.'); }
    });
    upstream = connect(target);
    upstream.on('message', (data, binary) => {
      if (ended) return;
      if (binary) {
        const bytes = Buffer.from(data as Buffer);
        if (client.bufferedAmount + bytes.length > MAX_VIDEO_BUFFER) { fail('backpressure', 'Musetalk video bağlantısı yavaşladı. Sohbeti kapatıp yeniden açın.'); return; }
        if (client.readyState === WebSocket.OPEN) client.send(bytes, { binary: true });
        return;
      }
      const text = data.toString();
      if (client.readyState === WebSocket.OPEN) client.send(text);
    });
    upstream.on('error', () => fail('connection', 'Musetalk sunucusuna ulaşılamadı. Sunucunun açık olduğunu ve SSH tünelini kontrol edin.'));
    upstream.on('close', () => { if (!ended) fail('upstream_closed', 'Musetalk bağlantısı sona erdi. Sohbeti kapatıp yeniden açın.'); });
  });

  const attach = (server: EventEmitter) => {
    const upgrade = (req: IncomingMessage, socket: Duplex, head: Buffer) => {
      if (req.url?.split('?')[0] !== '/api/musetalk/live') return;
      if (!sameOrigin(req)) { socket.end('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n'); return; }
      sockets.handleUpgrade(req, socket, head, client => sockets.emit('connection', client, req));
    };
    server.on('upgrade', upgrade);
    return () => server.off('upgrade', upgrade);
  };
  return { handler, attach, dispose: () => { for (const stop of active) stop(); sockets.close(); } };
}

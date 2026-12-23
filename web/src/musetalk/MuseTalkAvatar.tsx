import { useEffect, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { MuseTalkClient, liveUrl } from './client.ts';
import { MuseTalkVoice } from './voice.ts';

type Status = { reachable: boolean; busy?: boolean };
type Props = { muted?: boolean; onReady: (voice: MuseTalkVoice) => void; onState: (state: 'speaking' | 'idle') => void };

/** Bağlantı kurulamaz ya da koparsa art arda en çok bu kadar, artan aralıklarla (ms) yeniden denenir. */
const RETRY_DELAYS = [1000, 2000, 4000, 8000, 15000];
/** Canlı video yokken gösterilen durağan görüntü (avatarın boşta karesi). */
const STILL = '/musetalk/idle.jpg';
const CONNECTING = 'Musetalk avatarı bağlanıyor…';

/** Sohbet kutusu açıkken Musetalk sunucusuna bağlanır; kapanınca bağlantıyı (ve GPU oturumunu) bırakır.
 *  Bağlantı koparsa kendiliğinden yeniden bağlanır; canlı video yokken avatarın durağan görüntüsü görünür. */
export default function MuseTalkAvatar({ muted = false, onReady, onState }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const [live, setLive] = useState(false);
  const [note, setNote] = useState({ text: CONNECTING, busy: true, retry: false });
  const [client, setClient] = useState<MuseTalkClient>();
  const retry = useRef(() => {});
  const callbacks = useRef({ onReady, onState }); callbacks.current = { onReady, onState };
  useEffect(() => {
    if (!video.current) return;
    let cancelled = false, attempt = 0, reason = '', fatal = false, starting = false;
    let timer: ReturnType<typeof setTimeout> | undefined, stable: ReturnType<typeof setTimeout> | undefined;
    const session = new MuseTalkClient(video.current, liveUrl(location));
    const voice = new MuseTalkVoice(session);
    voice.onState = state => callbacks.current.onState(state);
    // Yeniden deneme: sınırlı sayıda ve artan aralıklarla. Denemeler tükenince kullanıcı dokunarak yeniden başlatır.
    const again = (why: string) => {
      if (cancelled) return;
      if (fatal) { setNote({ text: why, busy: false, retry: false }); return; }
      if (attempt >= RETRY_DELAYS.length) { setNote({ text: why, busy: false, retry: true }); return; }
      setNote({ text: `${why} Yeniden bağlanılıyor (${attempt + 1}/${RETRY_DELAYS.length})…`, busy: true, retry: false });
      timer = setTimeout(() => void connect(), RETRY_DELAYS[attempt++]);
    };
    const connect = async () => {
      if (cancelled || starting || session.state !== 'closed') return;
      starting = true; reason = '';
      const status = await fetch('/api/musetalk/status').then(response => response.json() as Promise<Status>).catch((): Status => ({ reachable: false }));
      starting = false;
      if (cancelled) return;
      if (!status.reachable) { again('Musetalk sunucusuna ulaşılamıyor.'); return; }
      if (status.busy) { again('Musetalk avatarı başka bir oturumda kullanılıyor.'); return; }
      await session.connect();                                       // sonuç onState ile gelir: live ya da closed
    };
    session.callbacks.onError = (text, code) => { if (code === 'autoplay') return; reason = text; if (code === 'unsupported') { fatal = true; again(text); } };
    session.callbacks.onState = state => {
      if (cancelled) return;
      if (state === 'live') { setLive(true); stable = setTimeout(() => { attempt = 0; }, 10000); }   // kısa süreli bağlantılar denemeyi sıfırlamaz
      else if (state === 'closed') { clearTimeout(stable); setLive(false); voice.reset(); again(reason || 'Musetalk bağlantısı koptu.'); }
    };
    retry.current = () => { if (fatal || starting || session.state !== 'closed') return; clearTimeout(timer); attempt = 0; setNote({ text: CONNECTING, busy: true, retry: false }); void connect(); };
    setClient(session); callbacks.current.onReady(voice);
    void connect();
    return () => { cancelled = true; clearTimeout(timer); clearTimeout(stable); voice.dispose(); session.close(); };
  }, []);
  return <>
    <video ref={video} className="musetalk-video" playsInline muted={muted} aria-label="Musetalk avatarı" data-live={live} onClick={() => client?.resume()} />
    {!live && <img className="musetalk-still" src={STILL} alt="" />}
    {!live && <div className="avatar-loading" role="status">{note.busy && <LoaderCircle size={16} className="spin" />}<span>{note.text}</span>{note.retry && <button type="button" className="musetalk-retry" onClick={() => retry.current()}>Yeniden dene</button>}</div>}
  </>;
}

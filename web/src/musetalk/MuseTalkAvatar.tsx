import { useEffect, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { MuseTalkClient, liveUrl } from './client.ts';
import { MuseTalkPlayer } from './player.ts';

type Status = { reachable: boolean; busy?: boolean };
type Props = { onReady: (player: MuseTalkPlayer) => void; onState: (state: 'speaking' | 'idle') => void };

/** Sohbet kutusu açıkken Musetalk sunucusuna bağlanır; kapanınca bağlantıyı (ve GPU oturumunu) bırakır. */
export default function MuseTalkAvatar({ onReady, onState }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const [live, setLive] = useState(false);
  const [message, setMessage] = useState('');
  const [client, setClient] = useState<MuseTalkClient>();
  const callbacks = useRef({ onReady, onState }); callbacks.current = { onReady, onState };
  useEffect(() => {
    if (!video.current) return;
    let cancelled = false;
    const session = new MuseTalkClient(video.current, liveUrl(location));
    const player = new MuseTalkPlayer(session);
    player.onState = state => callbacks.current.onState(state);
    session.callbacks.onState = state => { if (!cancelled) { setLive(state === 'live'); if (state === 'live') setMessage(''); else if (state === 'closed') setMessage(current => current || 'Musetalk bağlantısı kapandı. Sohbeti kapatıp yeniden açın.'); } };
    session.callbacks.onError = (text, code) => { if (!cancelled) setMessage(code === 'autoplay' ? text : text || 'Musetalk hatası.'); };
    setClient(session); callbacks.current.onReady(player);
    void (async () => {
      const status = await fetch('/api/musetalk/status').then(response => response.json() as Promise<Status>).catch((): Status => ({ reachable: false }));
      if (cancelled) return;
      if (!status.reachable) { setMessage('Musetalk sunucusuna ulaşılamadı. Sanal makinenin açık ve SSH tünelinin kurulu olduğunu kontrol edin.'); return; }
      if (status.busy) { setMessage('Musetalk avatarı başka bir oturumda kullanılıyor.'); return; }
      await session.connect().catch(error => { if (!cancelled) setMessage((error as Error).message); });
    })();
    return () => { cancelled = true; player.dispose(); session.close(); };
  }, []);
  return <>
    <video ref={video} className="musetalk-video" playsInline aria-label="Musetalk avatarı" data-live={live} onClick={() => client?.resume()} />
    {!live && <div className="avatar-loading" role="status">{!message && <LoaderCircle size={22} className="spin" />}{message || 'Musetalk avatarı bağlanıyor…'}</div>}
  </>;
}

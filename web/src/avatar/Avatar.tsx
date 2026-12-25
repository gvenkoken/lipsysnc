import { useEffect, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { MouthRenderer } from './renderer';
import { AvatarStage } from './stage';

export type AvatarMode = 'idle' | 'thinking' | 'speaking' | 'listening';
let cachedRig: Promise<MouthRenderer> | undefined;
function loadRig() {
  if (!cachedRig) cachedRig = MouthRenderer.load().catch(error => { cachedRig = undefined; throw error; });
  return cachedRig;
}

export default function Avatar({ frame, mode }: { frame: number; mode: AvatarMode }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [rig, setRig] = useState<MouthRenderer>();
  const [eye, setEye] = useState(1);
  const [error, setError] = useState('');
  useEffect(() => {
    let cancelled = false;
    void loadRig().then(value => { if (!cancelled) setRig(value); }).catch(reason => { if (!cancelled) setError((reason as Error).message); });
    return () => { cancelled = true; };
  }, []);
  // Çizim döngüsü AvatarStage'dedir; ağız karesi ve mod her çizimde ona aktarılır.
  const stage = useRef<AvatarStage | undefined>(undefined);
  const input = useRef({ frame, mode }); input.current = { frame, mode };
  if (stage.current) { stage.current.frame = frame; stage.current.mode = mode; }
  useEffect(() => {
    if (!rig || !canvas.current) return;
    const next = new AvatarStage(canvas.current, rig);
    next.frame = input.current.frame; next.mode = input.current.mode; next.onEye = setEye;
    stage.current = next; next.start();
    return () => { next.stop(); stage.current = undefined; };
  }, [rig]);
  return <>
    <canvas ref={canvas} className="avatar-canvas" width={1122} height={1117} role="img" aria-label="PMI Assistant avatarı" data-ready={!!rig} data-frame={frame} data-eye={eye} data-mode={mode} />
    {!rig && <div className="avatar-loading" role="status">{!error && <LoaderCircle size={22} className="spin" />}{error || 'Avatar hazırlanıyor…'}</div>}
    {mode === 'thinking' && <div className="thought" aria-hidden="true"><i /><i /><i /></div>}
  </>;
}

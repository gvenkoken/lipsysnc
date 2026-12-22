import { useEffect, useRef, useState } from 'react';
import { LoaderCircle } from 'lucide-react';
import { MouthRenderer } from './renderer';
import { EyeMotion, eyeMix } from './eyes';
import { HeadMotion } from './head';
import { frameOpenness, frameShape, mouthMix } from './poses';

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
  const [motion] = useState(() => new EyeMotion());
  const [head] = useState(() => new HeadMotion());
  const [error, setError] = useState('');
  useEffect(() => {
    let cancelled = false;
    void loadRig().then(value => { if (!cancelled) setRig(value); }).catch(reason => { if (!cancelled) setError((reason as Error).message); });
    return () => { cancelled = true; };
  }, []);
  const mouth = useRef(frame); mouth.current = frame;
  useEffect(() => {
    if (!rig || !canvas.current) return;
    const ctx = canvas.current.getContext('2d')!;
    let raf = 0, lastEye = -1, drawn = '', before = 0, position = 0, shape = 0, smile = 0, since = 0, lastMode = '';
    const preference = matchMedia('(prefers-reduced-motion: reduce)');
    // Tek çizim döngüsü: göz, baş duruşu ve ağız her karede örneklenir; değişiklik yoksa çizilmez.
    const tick = (now: number) => {
      if (document.hidden) return;
      const lively = !preference.matches, dt = before ? Math.min(100, now - before) : 16; before = now;
      if (mode !== lastMode) { lastMode = mode; since = now; }
      const eyeFrame = motion.sample(now, mode, lively);
      const pose = head.sample(now, mode, frameOpenness(mouth.current), lively);
      // Ağız hedef kareye sıçramaz; komşu kareler karıştırılarak ~30 ms içinde yaklaşır
      let goal = frameOpenness(mouth.current) * 4;
      if (lively && mode === 'thinking' && goal === 0 && now - since > 350) goal = 0.3;   // söze hazırlanırken dudaklar hafif aralanır
      const ease = (ms: number) => lively ? 1 - Math.exp(-dt / ms) : 1;
      position += (goal - position) * ease(goal > position ? 26 : 34);
      shape += (frameShape(mouth.current) - shape) * ease(60);
      // Dinlerken yumuşak ifade; konuşurken hafif, yavaşça değişen gülümseme
      const smileGoal = !lively ? 0 : mode === 'listening' ? 0.7 : mode === 'speaking' ? 0.5 + 0.2 * Math.sin(now / 2300) + 0.1 * Math.sin(now / 870) : 0;
      smile += (smileGoal - smile) * ease(450);
      if (Math.abs(goal - position) < 0.01) position = goal;
      const mix = mouthMix(position, shape, smile);
      const eyes = eyeMix(eyeFrame, motion.closure);
      const key = `${eyes.map(([id, weight]) => id + '@' + weight.toFixed(2)).join(',')}:${mix.map(([id, weight]) => id + '@' + weight.toFixed(2)).join(',')}:${eyeFrame}:${pose.x.toFixed(2)}:${pose.y.toFixed(2)}:${pose.rotate.toFixed(3)}:${pose.breath.toFixed(3)}:${pose.yaw.toFixed(2)}:${pose.brow.toFixed(2)}`;
      if (key !== drawn) { drawn = key; rig.render(ctx, { mouth: mix, eyes, brow: pose.brow }, pose); }
      if (eyeFrame !== lastEye) { lastEye = eyeFrame; setEye(eyeFrame); }
      raf = requestAnimationFrame(tick);
    };
    const resume = () => { cancelAnimationFrame(raf); motion.reset(performance.now()); head.reset(); if (!document.hidden) raf = requestAnimationFrame(tick); };
    document.addEventListener('visibilitychange', resume); preference.addEventListener('change', resume);
    raf = requestAnimationFrame(tick);
    return () => { cancelAnimationFrame(raf); document.removeEventListener('visibilitychange', resume); preference.removeEventListener('change', resume); };
  }, [rig, mode, motion, head]);
  return <>
    <canvas ref={canvas} className="avatar-canvas" width={1122} height={1117} role="img" aria-label="PMI Assistant avatarı" data-ready={!!rig} data-frame={frame} data-eye={eye} data-mode={mode} />
    {!rig && <div className="avatar-loading" role="status">{!error && <LoaderCircle size={22} className="spin" />}{error || 'Avatar hazırlanıyor…'}</div>}
    {mode === 'thinking' && <div className="thought" aria-hidden="true"><i /><i /><i /></div>}
  </>;
}

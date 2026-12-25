// Çizim avatarının dış yüzü. Tek çağrıyla kurulum için createAvatar; ince ayar için sınıflar ayrıca dışa açılır.
import { AudioLipSync } from './audio';
import { avatarMode, type LiveMode } from './mode';
import { MouthRenderer } from './renderer';
import { AvatarStage } from './stage';

export { AudioLipSync, AvatarStage, MouthRenderer, avatarMode };
export type { LiveMode };

/**
 * Avatarı verilen tuvale kurar ve çizimi başlatır.
 * assets: `assets/` klasörünün yayımlandığı adres; sonu '/' ile biter (içinde mouth-rig/ ve eye-rig/ bulunur).
 */
export async function createAvatar(canvas: HTMLCanvasElement, assets = '/avatar/') {
  const rig = await MouthRenderer.load(assets + 'mouth-rig/', assets + 'eye-rig/');
  const stage = new AvatarStage(canvas, rig);
  let reported: LiveMode = 'idle', sound = false;
  const apply = () => { stage.mode = avatarMode(reported, sound); };
  const audio = new AudioLipSync(frame => { stage.frame = frame; }, speaking => { sound = speaking; apply(); });
  stage.start();
  return {
    stage, audio,
    /** Ses çıkışını açar. Tarayıcı kuralı gereği bir kullanıcı tıklamasının içinden çağrılmalıdır. */
    unlock: () => audio.prepare(),
    /** Yanıt sesi bir akışsa (WebRTC, Web Audio). Sesi avatar çalar; aynı akışı ayrıca çalmayın. */
    speakStream: (stream: MediaStream) => audio.playStream(stream),
    /** Yanıt sesi bir <audio> öğesiyse. Öğe bittiğinde ya da durdurulduğunda ağız kendiliğinden kapanır. */
    async speakElement(element: HTMLMediaElement) {
      const done = () => { element.removeEventListener('ended', done); element.removeEventListener('pause', done); audio.stop(element); };
      element.addEventListener('ended', done); element.addEventListener('pause', done);
      await element.play();
      await audio.play(element);
    },
    /** Sesi ve ağzı durdurur (söz kesme, oturum kapanışı). */
    silence: () => audio.stop(),
    /** Yapay zekâ oturumunun durumu: 'idle' | 'listening' | 'thinking' | 'speaking'. Ses geldiğinde 'speaking' kendiliğinden gösterilir. */
    setMode(mode: LiveMode) { reported = mode; apply(); },
    dispose() { stage.stop(); audio.dispose(); },
  };
}
export type DrawnAvatar = Awaited<ReturnType<typeof createAvatar>>;

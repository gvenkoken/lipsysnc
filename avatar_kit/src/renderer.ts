import { MOUTH_POSES, baseFrame } from './poses';
import { REST_POSE, type HeadPose } from './head';

export const ASSET_PATH = '/mouth-rig/';
export const EYE_ASSET_PATH = '/eye-rig/';
type Crop = { x: number; y: number; width: number; height: number };
type Sprite = { id: number; file: string; width: number; height: number };
export type MouthManifest = {
  version: number;
  canvas: { width: number; height: number };
  crop: Crop; body: string; head: string; pivot: { x: number; y: number };
  openingOrder: number[];
  frames: (Sprite & { shape: string })[];
};
export type EyeManifest = { version: number; canvas: { width: number; height: number }; crop: Crop; frames: Sprite[]; brows: { crop: Crop; frames: Sprite[] } };
/** Yüzün o anki görünümü: karıştırılacak ağız ve göz kareleri (ağırlıkları toplamı 1), kaş kaldırma 0…1. */
export type Face = { mouth: readonly (readonly [number, number])[]; eyes: readonly (readonly [number, number])[]; brow: number };
const image = async (file: string, path: string) => { const i = new Image(); i.src = path + file; await i.decode(); return i; };
const BREATH = 0.0045;                                         // nefeste gövdenin dikey büyümesi
const YAW_STRIPS = 24, YAW_HALF_WIDTH = 300;
const PITCH_STRIPS = 28, PITCH_CENTRE = 450, PITCH_HALF_HEIGHT = 400;   // yüz ortası (göz–burun hizası) ve etki yarı yüksekliği (tuval pikseli)

// Gövde sabit katmandır; baş (taban + ağız + göz + kaş) ayrı kurulur ve boyun ekseninde hafifçe oynatılır.
// Zemin saydamdır: arka planı sahne (CSS) verir.
export class MouthRenderer {
  /** mouthPath, eyePath: katman klasörlerinin adresi (sonu '/' ile biter). */
  static async load(mouthPath = ASSET_PATH, eyePath = EYE_ASSET_PATH) {
    const response = await fetch(mouthPath + 'manifest.json');
    if (!response.ok) throw new Error('Ağız katmanları bulunamadı.');
    const manifest = await response.json() as MouthManifest;
    const eyesResponse = await fetch(eyePath + 'manifest.json');
    if (!eyesResponse.ok) throw new Error('Göz katmanları bulunamadı.');
    const eyes = await eyesResponse.json() as EyeManifest;
    if (manifest.version !== 5 || !manifest.body || !manifest.head || !manifest.pivot || eyes.brows?.frames.length !== 2) throw new Error('Avatar katmanları eski sürümde; yeniden üretin.');
    const ids = new Set(manifest.frames.map(frame => frame.id));
    if (ids.size !== manifest.frames.length || MOUTH_POSES.some(pose => !ids.has(pose.id)) || manifest.openingOrder?.join(',') !== MOUTH_POSES.map(pose => pose.id).join(',')) throw new Error('Ana ve ara ağız katmanları eksik veya sıraları farklı.');
    if (eyes.frames.length !== 10 || eyes.canvas.width !== manifest.canvas.width || eyes.canvas.height !== manifest.canvas.height) throw new Error('Göz katmanları baş ile eşleşmiyor.');
    const all = (frames: Sprite[], path: string) => Promise.all(frames.map(f => image(f.file, path)));
    const [body, head, layers, eyeLayers, browLayers] = await Promise.all([image(manifest.body, mouthPath), image(manifest.head, mouthPath), all(manifest.frames, mouthPath), all(eyes.frames, eyePath), all(eyes.brows.frames, eyePath)]);
    for (const picture of [body, head]) if (picture.width !== manifest.canvas.width || picture.height !== manifest.canvas.height) throw new Error('Baş ve gövde ölçüleri eşleşmiyor.');
    if (layers.some(layer => layer.width !== manifest.crop.width || layer.height !== manifest.crop.height)) throw new Error('Ağız katmanlarının ölçüsü eşleşmiyor.');
    if (eyeLayers.some(layer => layer.width !== eyes.crop.width || layer.height !== eyes.crop.height)) throw new Error('Göz katmanlarının ölçüsü farklı.');
    return new MouthRenderer(manifest, eyes, body, head, new Map(manifest.frames.map((frame, index) => [frame.id, layers[index]])), eyeLayers, browLayers);
  }
  private face: HTMLCanvasElement;
  private turned: HTMLCanvasElement;
  private nodded: HTMLCanvasElement;
  private faceKey = '';
  private constructor(readonly manifest: MouthManifest, readonly eyeManifest: EyeManifest, private body: HTMLImageElement, private head: HTMLImageElement, private layers: Map<number, HTMLImageElement>, private eyeLayers: HTMLImageElement[], private browLayers: HTMLImageElement[]) {
    this.face = document.createElement('canvas'); this.face.width = manifest.canvas.width; this.face.height = manifest.canvas.height;
    this.turned = document.createElement('canvas'); this.turned.width = manifest.canvas.width; this.turned.height = manifest.canvas.height;
    this.nodded = document.createElement('canvas'); this.nodded.width = manifest.canvas.width; this.nodded.height = manifest.canvas.height;
  }
  /** Baş tuvali: tabanın maskeyle boşaltılmış yerlerine katmanlar eklenir ("lighter"); ağırlıklı toplam kareler arasını yumuşatır. */
  private compose(face: Face) {
    const mouth = face.mouth.map(([id, weight]) => [this.layers.has(id) ? id : this.layers.has(baseFrame(id)) ? baseFrame(id) : 1, Math.round(weight * 50) / 50] as const).filter(([, weight]) => weight > 0);
    const brow = Math.round(Math.max(0, Math.min(1, face.brow)) * 25) / 25;
    const eyes = face.eyes.map(([id, weight]) => [Math.max(0, Math.min(this.eyeLayers.length - 1, id - 1)), Math.round(weight * 20) / 20] as const).filter(([, weight]) => weight > 0);
    const key = mouth.join('|') + ':' + eyes.join('|') + ':' + brow; if (key === this.faceKey) return; this.faceKey = key;
    const ctx = this.face.getContext('2d')!, { crop } = this.manifest, eyeCrop = this.eyeManifest.crop, browCrop = this.eyeManifest.brows.crop;
    ctx.globalAlpha = 1; ctx.globalCompositeOperation = 'copy'; ctx.drawImage(this.head, 0, 0);
    ctx.globalCompositeOperation = 'lighter';
    const total = mouth.reduce((sum, [, weight]) => sum + weight, 0) || 1;
    for (const [id, weight] of mouth) { ctx.globalAlpha = weight / total; ctx.drawImage(this.layers.get(id)!, crop.x, crop.y); }
    ctx.globalAlpha = 1 - brow; if (brow < 1) ctx.drawImage(this.browLayers[0], browCrop.x, browCrop.y);
    ctx.globalAlpha = brow; if (brow > 0) ctx.drawImage(this.browLayers[1], browCrop.x, browCrop.y);
    const eyeTotal = eyes.reduce((sum, [, weight]) => sum + weight, 0) || 1;
    for (const [index, weight] of eyes) { ctx.globalAlpha = weight / eyeTotal; ctx.drawImage(this.eyeLayers[index], eyeCrop.x, eyeCrop.y); }
    ctx.globalAlpha = 1;
  }
  /** Dönüş hissi: yüz dikey şeritlerle yeniden çizilir, ortası kenarlarından fazla kayar. Şerit sınırları tam piksele
   *  oturtulur (ara tuvalde dönme yok), böylece şeritler arasında çizgi oluşmaz. */
  private turn(yaw: number) {
    const { canvas: { width, height }, pivot } = this.manifest, ctx = this.turned.getContext('2d')!;
    const left = Math.max(0, Math.round(pivot.x - YAW_HALF_WIDTH)), right = Math.min(width, Math.round(pivot.x + YAW_HALF_WIDTH)), step = (right - left) / YAW_STRIPS;
    const shifted = (x: number) => Math.round(x + yaw * Math.cos(Math.PI / 2 * Math.max(-1, Math.min(1, (x - pivot.x) / YAW_HALF_WIDTH))) ** 2);
    ctx.globalCompositeOperation = 'copy'; ctx.drawImage(this.face, 0, 0); ctx.globalCompositeOperation = 'source-over';
    ctx.clearRect(left, 0, right - left, height);
    for (let i = 0; i < YAW_STRIPS; i++) {
      const x0 = left + i * step, d0 = shifted(x0), d1 = shifted(x0 + step);
      ctx.drawImage(this.face, x0, 0, step, height, d0, 0, d1 - d0, height);
    }
    return this.turned;
  }
  /** Öne/arkaya eğilme hissi: yüz yatay şeritlerle yeniden çizilir; yüzün ortası (göz, burun, ağız) saç tepesinden ve çeneden fazla kayar. */
  private nod(source: HTMLCanvasElement, pitch: number) {
    const { canvas: { width, height } } = this.manifest, ctx = this.nodded.getContext('2d')!;
    const top = Math.max(0, PITCH_CENTRE - PITCH_HALF_HEIGHT), bottom = Math.min(height, PITCH_CENTRE + PITCH_HALF_HEIGHT), step = (bottom - top) / PITCH_STRIPS;
    const shifted = (y: number) => Math.round(y + pitch * Math.cos(Math.PI / 2 * Math.max(-1, Math.min(1, (y - PITCH_CENTRE) / PITCH_HALF_HEIGHT))) ** 2);
    ctx.globalCompositeOperation = 'copy'; ctx.drawImage(source, 0, 0); ctx.globalCompositeOperation = 'source-over';
    ctx.clearRect(0, top, width, bottom - top);
    for (let i = 0; i < PITCH_STRIPS; i++) {
      const y0 = top + i * step, d0 = shifted(y0), d1 = shifted(y0 + step);
      ctx.drawImage(source, 0, y0, width, step, 0, d0, width, d1 - d0);
    }
    return this.nodded;
  }
  render(ctx: CanvasRenderingContext2D, face: Face, pose: HeadPose = REST_POSE) {
    const { canvas: { width, height }, pivot } = this.manifest;
    this.compose(face);
    const grow = pose.breath * BREATH, lift = (height - pivot.y) * grow;   // gövde alttan sabit, omuzlar yükselir; baş da onunla
    ctx.setTransform(1, 0, 0, 1, 0, 0); ctx.clearRect(0, 0, width, height);
    ctx.imageSmoothingQuality = 'high';
    ctx.setTransform(1 + grow * 0.4, 0, 0, 1 + grow, -width / 2 * grow * 0.4, -height * grow);
    ctx.drawImage(this.body, 0, 0);
    const angle = pose.rotate * Math.PI / 180, cos = Math.cos(angle), sin = Math.sin(angle);
    const px = pivot.x + pose.x, py = pivot.y + pose.y - lift;
    ctx.setTransform(cos, sin, -sin, cos, px - cos * pivot.x + sin * pivot.y, py - sin * pivot.x - cos * pivot.y);
    const turned = Math.abs(pose.yaw) < 0.05 ? this.face : this.turn(pose.yaw);
    ctx.drawImage(Math.abs(pose.pitch) < 0.5 ? turned : this.nod(turned, pose.pitch), 0, 0);
    ctx.setTransform(1, 0, 0, 1, 0, 0);
  }
}

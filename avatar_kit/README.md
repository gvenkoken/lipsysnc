# Çizim avatarı: taşınabilir paket

Konuşan çizim avatarını başka bir projede çalıştırmak için gereken her şey bu klasördedir: katman görselleri, sesten ağız hesabı, göz, baş ve nefes hareketi, tuvale çizim.

- Bağımlılığı yoktur; yalnızca tarayıcının Canvas 2D ve Web Audio özelliklerini kullanır. React, Vue ya da düz sayfada çalışır.
- Hangi yapay zekânın konuştuğundan bağımsızdır. Avatara iki şey verilir: yanıtın **sesi** ve oturumun **durumu**.

## Kurulum

1. `src/` klasörünü projenizin kaynakları arasına kopyalayın (ör. `src/avatar/`). Dosyalar TypeScript'tir ve Vite, webpack, Next gibi bir derleyici bekler.
2. `assets/` klasörünü statik dosya olarak yayımlayın (ör. `public/avatar/`). Sonuçta `/avatar/mouth-rig/manifest.json` adresi açılabilmelidir.
3. Sayfaya bir tuval koyup avatarı kurun:

```html
<div class="avatar"><canvas id="avatar"></canvas></div>
```

```css
/* Avatarın zemini saydamdır; arka planı siz verirsiniz. Tuvalin iç ölçüsü 1122×1117'dir. */
.avatar { background: radial-gradient(ellipse 62% 70% at 50% 36%, #465468 0%, #2f3a4b 38%, #1a212c 72%, #0d1117 100%); }
.avatar canvas {
  display: block; width: 100%; height: auto;
  /* Omuzlar resmin kenarında dik kesilir; bu maske iki yanı zemine doğru yumuşatır. */
  -webkit-mask-image: linear-gradient(90deg, transparent 2%, #000 13%, #000 87%, transparent 98%);
  mask-image: linear-gradient(90deg, transparent 2%, #000 13%, #000 87%, transparent 98%);
}
```

```ts
import { createAvatar } from './avatar';

const avatar = await createAvatar(document.querySelector<HTMLCanvasElement>('#avatar')!, '/avatar/');
```

Bu noktada avatar ekrandadır: nefes alır, göz kırpar, başını hafifçe oynatır. İlk kurulumda yaklaşık 4 MB görsel (62 dosya) indirilir.

## Yapay zekâyı bağlama

### 1. Sesi açın

Tarayıcılar sesi ancak bir kullanıcı hareketinden sonra çalar. Kullanıcının ilk tıklamasında (mikrofon ya da gönder düğmesi) şunu çağırın:

```ts
await avatar.unlock();
```

### 2. Yanıtın sesini verin

Ağız, verdiğiniz sesin içeriğinden sürülür. Sesi avatar çalar; aynı sesi ayrıca çalmayın, yoksa iki kez duyulur.

| Yapay zekânız sesi nasıl veriyor | Yapılacak |
| --- | --- |
| Akış (WebRTC) | `pc.ontrack = e => avatar.speakStream(e.streams[0]);` |
| Ses dosyası, adres ya da Blob (cümle cümle TTS) | `await avatar.speakElement(new Audio(url));` |
| Ham ses parçaları (WebSocket üzerinden PCM) | Parçaları kendi `AudioContext`'inizde `destination` yerine bir `createMediaStreamDestination()` düğümüne çalın; o düğümün `stream` değerini bir kez `avatar.speakStream(...)` ile verin. |

Ses başka bir alan adından geliyorsa `<audio>` öğesinde `crossOrigin = 'anonymous'` ve sunucuda CORS başlığı gerekir; yoksa tarayıcı sesi analize sessiz verir ve ağız oynamaz.

### 3. Durumu bildirin

```ts
avatar.setMode('listening');   // kullanıcı dinleniyor: hafif gülümseme, ara sıra baş onayı
avatar.setMode('thinking');    // yanıt hazırlanıyor: bakış yukarı, dudaklar aralanır
avatar.setMode('speaking');    // yanıt başladı
avatar.setMode('listening');   // yanıt bitti
avatar.setMode('idle');        // oturum kapalı
```

Yanıtın başını ve sonunu bildirmek önemlidir. Bildirmezseniz avatar konuşmayı yalnızca sesten anlar ve cümle aralarındaki kısa sessizliklerde "dinliyor" durumuna girip çıkar. Yanıt bittiğini ses bitmeden bildirseniz bile ağız, ses susana kadar konuşmayı sürdürür.

### 4. Söz kesme ve kapanış

```ts
avatar.silence();   // sesi ve ağzı hemen durdurur (kullanıcı araya girdiğinde)
avatar.dispose();   // sayfadan kaldırırken: çizimi ve ses bağlamını kapatır
```

### Örnek: WebRTC ile canlı oturum

```ts
const avatar = await createAvatar(canvas, '/avatar/');

startButton.onclick = async () => {
  await avatar.unlock();
  const pc = new RTCPeerConnection();
  pc.ontrack = e => avatar.speakStream(e.streams[0]);
  // ... bağlantıyı kendi yapay zekâ hizmetinizle kurun ...
  avatar.setMode('listening');
};

// Hizmetinizin olaylarını duruma çevirin (adlar hizmete göre değişir):
session.on('responseStarted', () => avatar.setMode('thinking'));
session.on('audioStarted', () => avatar.setMode('speaking'));
session.on('audioEnded', () => avatar.setMode('listening'));
session.on('closed', () => { avatar.silence(); avatar.setMode('idle'); });
```

### React'te

```tsx
import { useEffect, useRef } from 'react';
import { createAvatar, type DrawnAvatar } from './avatar';

function Avatar({ onReady }: { onReady: (avatar: DrawnAvatar) => void }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    let avatar: DrawnAvatar | undefined, cancelled = false;
    void createAvatar(canvas.current!, '/avatar/').then(value => { if (cancelled) value.dispose(); else { avatar = value; onReady(value); } });
    return () => { cancelled = true; avatar?.dispose(); };
  }, []);
  return <canvas ref={canvas} />;
}
```

## Bilinmesi gerekenler

- **Ses 90 ms geç çalınır.** Ağız yumuşatması bu kadar sürdüğü için ses de o kadar bekletilir; böylece ağız sesten geri kalmaz.
- **Ağız şekli bir erkek sese göre ayarlıdır** (OpenAI `ash`, Türkçe). Başka bir seste ağzın açılıp kapanması aynı şekilde çalışır; yuvarlak (o, u) ve yayvan (e, i) ayrımı daha az isabetli olabilir. Ağırlıklar `src/spectral.ts` içindeki `SHAPE_WEIGHTS` tablosundadır ve ana depodaki `avatar_rig/scripts/fit_shape.py` ile yeni sese göre yeniden öğrenilir.
- **Küçük gösterim için tasarlanmıştır** (yaklaşık 200–300 piksel genişlik). Çok büyütülürse katman kenarları görünür hâle gelebilir.
- Kullanıcı işletim sisteminde "hareketi azalt" seçmişse baş ve göz hareketi kapanır; ağız çalışmaya devam eder.
- Sekme gizlendiğinde çizim durur, geri gelindiğinde kendiliğinden sürer.
- Metinler ve hata iletileri Türkçedir.

## Dosyalar

| Dosya | İşi |
| --- | --- |
| `src/index.ts` | Dış yüz: `createAvatar` ve dışa açılan sınıflar |
| `src/stage.ts` | Çizim döngüsü: her karede ağız, göz, baş ve gülümsemeyi birleştirir |
| `src/audio.ts` | Sesi çalar ve her an için ağız karesini üretir |
| `src/spectral.ts` | Sesin frekans içeriğinden ağız açıklığı ve şekli |
| `src/poses.ts` | Ağız kareleri, kareler arası karışım, gülümseme |
| `src/eyes.ts` | Göz kırpma ve bakış |
| `src/head.ts` | Baş hareketi, nefes, kaş |
| `src/mode.ts` | Bildirilen durum ile sesin birleşimi |
| `src/renderer.ts` | Katmanları yükler ve tuvale çizer |
| `assets/mouth-rig/` | Gövde, baş, 46 ağız katmanı ve `manifest.json` |
| `assets/eye-rig/` | 10 göz katmanı, 2 kaş katmanı ve `manifest.json` |

Avatarın görünümünü ya da hareket miktarını değiştirmek için: baş hareketi sınırları `src/head.ts` içindeki `HEAD_LIMITS`, göz kırpma sıklığı `src/eyes.ts` içindeki `EYE_TIMING`.

## Güncelleme

Bu klasör lipsysnc deposunda `npm run avatar-kit` komutuyla üretilir. `README.md` ve `src/index.ts` dışındaki dosyalar oradaki kaynakların kopyasıdır; kalıcı değişiklikleri ana depoda yapın.

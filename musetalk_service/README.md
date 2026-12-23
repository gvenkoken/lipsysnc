# MuseTalk canlı avatar servisi

> Bu klasör, lipsysnc'deki **Musetalk avatar** modunun GPU sunucusunda çalışan tarafıdır. Kaynak artık burada tutulur. İlk kopya `Desktop\Me\MuseTalk-Live` klasöründeydi.
>
> **VM'deki karşılıkları:**
> - `server/*` → `~/audit/live/`
> - `web/*` → `~/audit/live/web/`
> - `lab/avatar_lab.py` → `~/audit/avatar_lab.py`: servis modelleri ve harmanlamayı buradan alır. `prep` komutu da yeni avatar hazırlar.
> - `lab/analyze.py` → `~/audit/analyze.py`: kalite ölçümü.
>
> **Yükleme:** `scp -i <anahtar.pem> server/live_server.py azureuser@<vm>:audit/live/`, ardından `~/audit/live/run_live.sh stop && ~/audit/live/run_live.sh start`. `run_live.sh` Windows'tan kopyalanırsa satır sonu için `sed -i 's/\r$//' run_live.sh`.

Bir web projesinden kullanılabilen canlı avatar. Web projesi ses gönderir (TTS'in ürettiği cümleler ya da gerçek zamanlı bir modelin akan sesi); servis, dudak senkronlu videoyu ve aynı sesi tek bir akış olarak geri gönderir. Konuşma yokken avatar, altlık videonun döngüsünde bekler; akış kesilmez.

```text
web projesi ──PCM16 ses + flush/interrupt──▶  WebSocket /ws  (Azure T4 VM, ~/audit/live)
            ◀──fMP4 (H.264 + AAC) + olaylar──  Whisper → UNet (TRT) → VAE (TRT) → harmanlama → NVENC
<video> + MediaSource (musetalk-live.js)
```

## Dosyalar

| Dosya | Görev |
|---|---|
| `server/live_server.py` | Servis: model yükleme, oturum, GPU/harmanlama/saat/ffmpeg iş parçacıkları, WebSocket, demo sayfası |
| `server/run_live.sh` | VM'de `start` / `stop` / `status` / `fg` |
| `server/test_client.py` | Tarayıcısız test: cümle cümle gönderim, `--interrupt`, `--stream` (mikrofon gibi gerçek zamanlı) |
| `web/musetalk-live.js` | Herhangi bir web projesine eklenecek istemci (bağımlılık yok, ES modül) |
| `web/index.html` | Demo: örnek ses, dosya, bas-konuş mikrofon, susturma, ölçümler |

Servis, `~/audit/avatar_lab.py` içindeki model ve harmanlama kodunu kullanır. Avatar `~/audit/avatars/man_P10` klasöründedir; `Avatar_15s.mp4` tam çözünürlükte hazırlanmıştır (1086×1448); yayın 720×960'a küçültülür (`--out_h 960`), böylece 256 piksel üretilen ağız kendi boyutuna yakın kalır ve aynı bit hızında görüntü daha temiz olur.

## Çalıştırma

VM'de (servis yalnızca `127.0.0.1:8765` adresini dinler; dışarıya port açılmaz):

```bash
~/audit/live/run_live.sh start      # ~13 sn'de hazır; log: ~/audit/live/server.log
~/audit/live/run_live.sh status
~/audit/live/run_live.sh stop
```

Bilgisayardan SSH tüneli:

```powershell
ssh -i <anahtar.pem> -N -L 8765:127.0.0.1:8765 azureuser@<vm-ip>
```

Ardından tarayıcıda **http://127.0.0.1:8765/** adresini açıp **Bağlan**'a basın. `localhost` güvenli kabul edildiği için mikrofon da çalışır.

Güncelleme: `server/*` → `~/audit/live/`, `web/*` → `~/audit/live/web/` (scp), sonra `run_live.sh stop && run_live.sh start`.

## Protokol (`ws://…/ws?sr=24000`)

| Yön | Mesaj | Anlamı |
|---|---|---|
| istemci → | ikili | PCM16 LE mono ses, `sr` hızında. Açık konuşmaya eklenir; açık konuşma yoksa yenisi başlar |
| istemci → | `{"type":"flush"}` | Konuşmanın sonu (bir TTS cümlesi ya da akan bir yanıtın bitişi). Sıradaki konuşma boşluksuz arkasından oynar |
| istemci → | `{"type":"interrupt"}` | Söz kesme: sıradaki her şey atılır, avatar boşta döngüsüne döner |
| → istemci | `{"type":"init", mime, width, height, fps, sample_rate}` | Ardından gelen ilk ikili mesaj MP4 init segmentidir |
| → istemci | ikili | `moof+mdat` parçaları (~80 ms) |
| → istemci | `{"type":"utterance", id, state, stream_t, latency_ms}` | `started` / `ended`. `stream_t` = videodaki başlangıç saniyesi |
| → istemci | `{"type":"stats", out_fps, gen_fps_busy, whisper_ms, underruns, …}` | 2 sn'de bir |
| → istemci | `{"type":"error", code}` | `busy`: GPU'da zaten bir oturum var (T4 başına 1) |

`sr` 25'e bölünebilmelidir (16000, 24000, 48000). OpenAI TTS'in `pcm` çıktısı 24 kHz olduğu için doğrudan gönderilebilir. Ses videonun içinde gelir; TTS sesi tarayıcıda ayrıca çalınmamalıdır.

## Bir web projesine ekleme

```js
import { MuseTalkLive } from './musetalk-live.js';
const avatar = new MuseTalkLive({ url: 'ws://127.0.0.1:8765/ws', video: videoElement, sampleRate: 24000 });
await avatar.connect();                       // bir tıklama içinde çağırın (sesli otomatik oynatma kuralı)
for (const sentence of ttsSentences) {        // ör. backend'den gelen 24 kHz PCM
  avatar.sendPcm16(new Int16Array(pcmArrayBuffer));
  avatar.flush();
}
avatar.interrupt();                           // kullanıcı söze girince
avatar.addEventListener('shown', e => console.log(e.detail.end_to_end_ms));
```

Üretimde tarayıcı servise doğrudan bağlanmamalıdır. Backend, WebSocket'i aynı origin'den aktarmalı (lipsysnc'deki Gemini aktarımı gibi), servis adresini kendi ortam değişkeninde tutmalıdır.

## Ölçümler (2026-12-22, T4, Avatar_15s 1086×1448, 12 sn Türkçe ses)

| Ölçüt | Sonuç |
|---|---|
| Çıkış | Sabit 25 FPS; konuşmalar arasında boşluk yok |
| Üretim hızı (konuşurken GPU) | 28–30 kare/sn (tam cümle), 26–27 kare/sn (mikrofon akışı) |
| Ses → ilk konuşan kare (sunucu) | Tam cümle: ~350 ms. Parça parça gelen ses: ~500 ms. Mikrofon akışı: ~800 ms |
| Ekranda ağız hareketi (Chrome, tünel üzerinden) | Ses gönderiminden ~1.5 sn. Oynatma tamponu ~460 ms |
| Ağız–ses uyumu (akıştan ölçüldü) | r = 0.72, kayma ≤ 1 kare; sessizlikte ağız kapalı |
| Söz kesme | Anında boşta döngüsüne dönüyor |
| Takılma | 12 sn'de 0–1 kare |
| Bant genişliği | ~3 Mbit/sn video + 96 kbit/sn ses |
| VRAM | ~3.5 GB (cihaz geneli) |

## Sınırlar ve sonraki adımlar

- **Tek oturum:** T4 başına 1 oturum. İkinci bağlantı `busy` hatası alır.
- **Gecikmeyi azaltma:**
  - Yapıldı: parça süresi 80 ms, akış ön beklemesi 8 kare, tarayıcı oynatma hedefi 180 ms (varsayılanlar). Ses, ağız sesin gerisinde kalmasın diye 40 ms geciktirilir (`--audio_delay_ms`).
  - Mikrofon modunda baştaki payı 12 kareden 8 kareye indirmek.
  - İlk parti için 2 kare denemek.
- **Mikrofon modunda Whisper:** Her yeni parçada baştan hesaplanıyor (%7–9 GPU). Kayan pencereyle kısaltılabilir.
- **Kalıcı servis:** systemd ile kalıcı servis yapmak. Bu, `~/audit` dışına yazmayı gerektirir; onayla yapılacak.
- **Konuşma/dinleme altlıkları:** Konuşmaya göre altlık değiştirmek (`Listening.mp4`). Bunun için ikinci bir avatar hazırlığı ve geçiş karesi gerekir.
- **Güvenlik:** Tünel geliştirme içindir. Üretimde servis yalnızca backend'den erişilebilir olmalıdır (NSG kuralı ya da özel ağ; onay gerektirir). Kimlik doğrulama eklenmelidir.

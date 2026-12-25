# MuseTalk 1.5 (Azure T4) – entegrasyon notları

Durum: **entegre edildi (2026-12-22): panodaki Avatar kutusunda "Musetalk avatar".** Bu dosya, kendi sunucumuzda çalışan (self-hosted) avatar modunun doğrulanmış verilerini, kullanımını ve kalan işleri toplar.

## Musetalk avatar modu (kullanım)

1. **VM'i aç:** Azure'da `rg-musetalk-poc` grubundaki `vm-musetalk-poc`.
2. **Servisi başlat:** `ssh … azureuser@<vm>` ile bağlan, `~/audit/live/run_live.sh start` çalıştır. Yaklaşık 13 sn'de hazır olur.
3. **Tüneli aç:** `ssh -i <anahtar.pem> -N -L 8765:127.0.0.1:8765 azureuser@<vm>`. Başka bir adres kullanılacaksa `backend/.env.local` içinde `MUSETALK_URL` tanımlanır.
4. **Avatarı seç:** Panodaki **Avatar** kutusundan **Musetalk avatar** seçilir. Sohbet açılınca avatar bağlanır, kapanınca bağlantı ve GPU oturumu bırakılır.

**Akış:** Sohbet açılınca OpenAI gerçek zamanlı oturumu (Çizim avatardakiyle aynı; `backend/src/realtime.ts`) mikrofon kapalı kurulur (ses: `ash`, iki avatarda da aynı). Yazı ya da mikrofon → OpenAI Realtime (sesten sese). Modelin yanıt sesi tarayıcıda çalınmaz: yakalanır, 24 kHz PCM olarak `/api/musetalk/live` üzerinden servise akıtılır. Servis dudak senkronlu videoyu, sesi içine gömülü fMP4 olarak geri yollar; duyulan tek ses videonun sesidir. Uzun yanıtlar cümle aralarındaki duraklardan bölünerek kısa konuşmalar hâlinde gider (servis kısa konuşmaları takılmadan yetiştirir); durakta ve yanıt bitince `flush`, söz kesilince (durdur düğmesi, yeni soru ya da kullanıcının konuşmaya başlaması) `interrupt` gider. Yanıt metni model ürettikçe sohbette görünür. Mikrofon düğmesi mikrofonu açıp kapatır (izin ilk açılışta istenir).

**Gecikme (2026-12-22, Chrome, tünel üzerinden):** yazılı soru → ağız hareketi 1,9–2,4 sn (ortanca ≈2,1 sn; önceki STT → LLM → TTS hattında 3,3–4,9 sn). Dağılım: modelin ilk sesi ≈0,7 sn, sesin yakalanması ≈0,2–0,3 sn, servis ≈0,6 sn, video aktarımı ve oynatma tamponu ≈0,4–0,5 sn. Sesli soruda, konuşmanın bittiği algılandıktan sonra ≈1,7–1,8 sn.

**Bağlantı sağlamlığı:** Video akışı başlamaz (8 sn), durur (4 sn veri gelmez) ya da bağlantı koparsa bekleyen konuşma sonlanır ve tarayıcı 1, 2, 4, 8 ve 15 sn aralıklarla en çok 5 kez yeniden bağlanır; durum avatarın üstünde yazar. Denemeler tükenince **Yeniden dene** düğmesi çıkar. Canlı video yokken avatarın durağan görüntüsü (`web/public/musetalk/idle.jpg`) gösterilir; yanıtlar metin olarak gelmeye devam eder. Avatar değişirse bu görüntü de yeniden üretilmelidir (canlı akışın boşta bir karesi).

**Kod:**
- Web: `web/src/musetalk/`. `client.ts`: WebSocket + MediaSource, canlı uca yakın oynatma, kopma algılama. `voice.ts`: model sesini yakalar ve servise akıtır (`SpeechGate`: yalnızca model konuşurken gönderir, duraklardan böler; `MuseTalkVoice`: konuşma olayları, söz kesme). `MuseTalkAvatar.tsx`: avatar bileşeni, yeniden bağlanma, durağan görüntü. Oturum mantığı `web/src/App.tsx` ve `web/src/chat/realtime.ts` içinde.
- Backend: `backend/src/musetalk.ts`. Aynı origin kontrolü, tek oturum, yalnızca `flush`/`interrupt` komutları geçer; servis adresi tarayıcıya verilmez.
- Testler: `web/tests/musetalk.test.ts`, `backend/tests/musetalk-server.test.ts`.
- Servis kaynağı: `musetalk_service/` (bu projede; protokol, çalıştırma ve ölçümler oradaki README'de).
- Devam etmek için bilgiler, erişim ve kalan işler: `docs/musetalk-handoff-prompt.md`. Altlık video promptu: `docs/musetalk-altlik-prompt.md`.

Ayrıntılı denetim raporu: `Desktop\Me\MuseTalk-Audit\AUDIT.md` (2026-12-22).

## Mevcut akışa nasıl oturur

lipsysnc akışı: Avatar (web) → STT → LLM → TTS → Avatar (web).

MuseTalk yalnızca son halkanın yerine geçer: **TTS sesi girer, dudak senkronlu video çıkar.** Mevcut modlardan farkları:

- Ses temelli çalışır; metin ya da harf zamanlaması gerekmez. `web/src/video-avatar/timing.ts` içindeki `TimingProvider` gibi bir zamanlama arayüzüne ihtiyaç yok.
- Video sunucuda üretilir ve tarayıcıya WebRTC ile akar. Bu yapı Synthesia ve Gemini modlarına benzer, yerel Video avatar moduna benzemez.
- Avatar başına bir kez hazırlık gerekir: yüz tespiti, maske ve latentler önceden hesaplanır. Canlı akışta yalnızca UNet ve VAE çalışır.

Planlanan bileşenler (henüz yok):
- **Avatar servisi:** MuseTalk + TensorRT, GPU VM üzerinde. LiveTalking ya da benzeri bir WebRTC sunucusu.
- **Backend uç noktası:** Oturum açma/kapama ve SDP aktarımı; anahtarlar yalnızca backend'de, mevcut `realtime.ts` / `synthesia.ts` düzeniyle.
- **Web:** Yeni mod seçeneği ve video elementi.

## Doğrulanmış sayılar (T4, 60 sn Türkçe ses, tek oturum)

| Ölçüt | PyTorch FP16 (batch 8) | TensorRT FP16 (batch 8) |
|---|---|---|
| Yalnızca GPU (UNet + VAE) | 14.7 FPS | 27.4–29.6 FPS |
| Uçtan uca, sıralı (Whisper + UNet + VAE + blend + encode) | 13.2 FPS | 22.7–24.2 FPS |
| İlk kare (avatar tarafı, Whisper dahil) | ~600 ms | ~370 ms |
| VRAM (cihaz geneli) | 4.4–6.9 GB | 4.2 GB |
| TRT ve PyTorch çıktı farkı | — | Son karede PSNR 76 dB (gözle aynı) |

Sonuçlar:
- **T4 başına gerçekçi kapasite 1 eş zamanlı oturum.** Bu bir çıkarım; eş zamanlılık test edilmedi.
- **25 FPS'e ancak paralel çalışmayla ulaşılır:** CPU işi (blend + encode) GPU ile paralel yürütülmeli. Darboğaz VAE decoder (~27–29 ms/kare).
- **Konuşma gecikmesi ölçülmedi.** Avatar tarafındaki ~0.37 sn'ye STT, LLM, TTS, ağ ve WebRTC eklenecek.
- **Türkçe dudak senkron kalitesi değerlendirilmedi.** Türkçe ses teknik olarak sorunsuz işleniyor.
- **Video avatar denenmedi.** Test edilen avatar 2 karelik bir fotoğraftı; gerçek bir video avatarla yeniden ölçülmeli.

## Ağız çevresi ve göz kırpma düzeltmeleri (2026-12-23)

Kullanıcı kaydında iki kusur görüldü: konuşurken ağız çevresinin ten rengi değişiyor, kapalı göz yapay duruyordu.

- **Ten rengi ve netlik:** Modelin çizdiği alt yüz kaynaktan koyu, kızıl ve dokusuzdu; sessizlikte ham kareye dönülünce fark sıçrama olarak görünüyordu. Servis artık açılışta her altlık kare için düzeltme haritası çıkarıyor (ten rengi ciltten öğrenilir, doku dudak çevresi dışında geri eklenir). Yayın sırasında ek maliyet yok.
- **Göz kırpma:** Kusur altlık videodaydı (göz kapağı yerine düz yama). Üç kırpma, aynı kareden üretilen yarı kapalı ve kapalı göz resimleriyle yeniden kuruldu; avatar `man_P11` olarak yeniden hazırlandı.
- **Denenip bırakılan:** Sessizlikte üretilen ağzı bekletmek ağız–ses uyumunu bozdu (r 0,59 → 0,40).

Sayılar ve ayarlar: `musetalk_service/README.md`.

## Erkek avatar testi ve iyileştirmeler (2026-12-22)

Ayrıntılar: `Desktop\Me\MuseTalk-Audit\iyilestirme\IYILESTIRME.md`. Videolar ve kod aynı klasörde.

**Önerilen yapılandırma:**
- **Görüntü:** Boşta video avatarı, 720×960. Fotoğraftan LivePortrait ile bir kez üretiliyor; yalnızca göz kırpma ve baş hareketi aktarılıyor.
- **Model:** TRT UNet + TRT VAE (batch 8 için ayarlı engine), batch 8; düşük gecikme gerekiyorsa batch 4.
- **Son işlemler:**
  - Sessizlik geçidi: sessizlikte ağız kapanıyor, GPU çalışmıyor.
  - Doku aktarımı: cilt dokusu geri ekleniyor.
  - Hafif keskinleştirme.
- **Kodlama:** NVENC.

| Ölçüt | Varsayılan MuseTalk | Önerilen |
|---|---|---|
| FPS (T4, tek oturum, encode dahil) | 26.0 | 28.0 (batch 4: 27.0) |
| İlk kare (avatar tarafı) | 365 ms | 394 ms (batch 4: 220 ms) |
| Ağız açıklığı ile ses korelasyonu | 0.23 | 0.53 |
| Sessizlikte ağız | Açık kalıyor | Kapanıyor |
| Göz kırpma / baş hareketi | Yok | Var |

**Entegrasyona etkileri:**
- **Sessizlik geçidi** TTS'in sessizlik bilgisinden beslenmeli. Mevcut kuyruk yapısındaki (`web/src/chat/assistant.ts`) cümle sınırları bunun için uygun.
- **Avatar hazırlığı çevrimdışı ve avatar başına bir kez:** fotoğraf → boşta videosu → MuseTalk ön hesaplaması.
- **TAESD decoder 74 FPS veriyor** (T4 başına 2 oturum mümkün olabilir), ama dişlerde artefakt var. İnce ayar yapılmadan kullanılmamalı.
- **Açık ağızlı fotoğrafı diş referansı olarak kullanmak sonucu kötüleştirdi;** gerekmiyor.

## Üretilmiş altlık videolarla test (2026-12-22, son durum)

Altlık videolar `Desktop\video\` klasöründe: `Avatar_15s.mp4` (konuşma altlığı), `Listening.mp4` (dinleme), `PMI_TR_15s.mp4`. Üçü de 1086×1448, 30 fps, 15 sn. Kamera sabit, ağız kapalı, ilk ve son kare neredeyse aynı (döngüye uygun). `PMI_TR_15s`, `Avatar_15s`'in ağzı seslendirilmiş hâlidir; altlık olarak kullanılmaz.

**Seçilen altlık: `Avatar_15s.mp4`, tam çözünürlük.** Önerilen yapılandırmayla (TRT UNet + TRT VAE opt8, batch 8, sessizlik geçidi, doku aktarımı, keskinleştirme, NVENC), 60 sn Türkçe sesle:

| Altlık | FPS | İlk kare | Ses–ağız r | Sessizlikte ağız | Cilt/ağız netliği (kaynağa göre) | Fazladan titreme |
|---|---|---|---|---|---|---|
| Fotoğraf (C_final) | 27.9 | – | 0.535 | 0.019 | 0.68 / 0.89 | 1.9 |
| Gemini, ağzı konuşan, zoomlu (G1) | 29.85 | 344 ms | 0.26 | 0.078 | 1.58 / 1.02 | 3.5 |
| **Avatar_15s, 1086×1448** | **28.15** | **360 ms** | **0.534** | **0.021** | **0.96 / 0.93** | **1.7** |
| Avatar_15s, 544×724 | 28.0 | 387 ms | 0.556 | 0.021 | 1.02 / 1.33 | 1.85 |

- Darboğaz GPU (UNet ~10 ms + VAE ~28.6 ms/kare). Çözünürlüğü düşürmek FPS'i artırmıyor.
- Altlığın ağzı kapalı ve kamerası sabit olmalı. Ağzı konuşan altlık ses uyumunu yarıya düşürür.
- Zayıf nokta: Avatar_15s'te baş hareketi az (yaw aralığı ~4°). Konuşurken `Avatar_15s`, dinlerken `Listening` kullanılabilir. Daha belirgin baş hareketli yeni bir altlık da üretilebilir (45 sn'lik tek video promptu hazır).
- Örnek çıktı: `Desktop\Me\MuseTalk-Audit\iyilestirme\P10_avatar15s_final.mp4`.

## Maliyet (akış panosundaki aylık tahmin için)

Kaynak: Azure Retail Prices API, Italy North, Linux.

| Kalem | Fiyat |
|---|---|
| NC4as_T4_v3, kullandıkça öde | $0.615/saat → 7/24 ≈ $449/ay |
| NC4as_T4_v3, Spot (kesilebilir) | $0.174/saat |
| 128 GB StandardSSD (E10) OS diski | ≈ $9.6/ay (VM kapalıyken de ödenir) |
| Statik genel IP | Ayrıca ücretlenir (VM kapalıyken de) |

Bir T4 aynı anda tek oturum yayınlar ve sunucu dakikalık kiralanamaz; açık kaldığı her saat, boş beklese de ödenir. Bu yüzden akış panosu GPU kalemini konuşma dakikasından değil, en yoğun anda gereken sunucu sayısından hesaplar (`web/src/flow/cost.ts`, `gpuPlan`):

- Kullanım ayda 22 iş günü × 8 saat = 176 saate yayılır; sunucular yalnızca bu saatlerde açıktır.
- Ortalama eş zamanlı oturum = aylık konuşma dakikası ÷ (176 × 60). En yoğun an bunun 3 katı sayılır; sunucu sayısı yukarı yuvarlanır, en az 1.
- Aylık tutar = sunucu × (176 saat × $0.615 + $9.6 disk).

Örnek: 1.000 kullanıcı × 30 dk = 30.000 dk → ortalama 2,8 oturum → 9 sunucu → ≈ $1.061/ay. Mesai saatleri ve yoğunluk katsayısı varsayımdır; gerçek kullanım verisiyle güncellenmeli.

## Entegrasyondan önce yapılacaklar

1. **Avatar servisini yazmak:** LiveTalking + WebRTC ile, TRT engine'leri kullanan bir servis. Bugün TRT yalnızca bir benchmark betiğinde (`scripts/realtime_profile_full_trt.py`) kullanılıyor.
2. **Whisper'ı akışa uygun hale getirmek:** Ses parça parça (chunk) işlenmeli; TTS parçaları geldikçe video üretilmeli.
3. **Uçtan uca gecikmeyi ölçmek:** Mesaj → ilk ses → ağzın ilk hareketi. Mevcut `artifacts/avatar-video-report.json` ölçümüyle karşılaştırılabilir biçimde.
4. **2 oturumla eş zamanlılık testi yapmak.** Gerekirse L4 ya da A10 ile kıyaslamak.
5. **Video avatar ile test etmek;** Türkçe dudak senkronu için insan değerlendirmesi ya da SyncNet skoru almak.
6. **Güvenliği sıkılaştırmak:** VM'in SSH'ı şu an tüm internete açık (NSG `*`). Servis portları yalnızca backend'in IP'sine açılmalı.
7. **Ortamı sadeleştirmek:** PyTorch ve TensorRT tek ortamda ya da container'da toplanmalı; engine'ler GPU tipine (sm75) ve TensorRT 10.13'e bağlı.

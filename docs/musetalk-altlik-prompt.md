# Musetalk altlık videosu için üretim promptu

MuseTalk, avatarın ağzını bir **altlık video** üzerine çizer. Altlık videoda kamera sabit, ağız kapalı ve hareketler döngüye uygun olmalıdır. Şu anki altlık `Desktop\video\Avatar_15s.mp4` bu koşulları sağlıyor, ama baş hareketi az. Aşağıdaki prompt, üç bölümü tek bir 45 sn'lik videoda ister; bölümler ayrıca kesilir. Kapalı ağızlı erkek portresi ilk kare olarak eklenir.

**Altlıkta aranan şartlar:**
- Kamera sabit; zoom ya da kayma yok.
- 2. ve 3. bölümde ağız hiç açılmıyor.
- Bölüm sınırlarında nötr poz var.
- Kimlik aynı kalıyor.

```
Image-to-video, 45 seconds, single continuous shot. Use the attached portrait as the first frame and keep the exact same man, face, hair, navy blazer, light-blue shirt and light-blue background for the whole video.

CAMERA (whole video): static tripod shot, locked-off, no zoom, no push-in, no pan, no cuts, no camera shake. Framing never changes: head and upper chest exactly as in the reference image. Even, soft studio lighting that does not change. No on-screen text, no subtitles, no captions, no logos, no background music.

The video has three clearly separated parts. Each part starts and ends in the same neutral pose as the reference image (facing camera, mouth closed, relaxed face), held still for about 1 second.

PART 1 (0–15 s) – SPEAKING IN TURKISH:
The man speaks directly to the camera in natural, fluent Turkish, with a calm, confident, professional male voice at a moderate pace. Clear, accurate lip movements for every syllable, natural teeth and tongue visibility. Natural head motion while speaking: small turns left and right (up to about 15 degrees), small nods on stressed words, occasional eyebrow raises, a slight friendly smile between sentences, natural blinking every 3–5 seconds, subtle breathing in the shoulders. He says exactly:
"Philip Morris International, yaklaşık 170 ülkede faaliyet gösteren, dünyanın en büyük tütün ve nikotin şirketlerinden biridir. Marlboro ve Parliament'ın yanı sıra IQOS ve ZYN gibi dumansız alternatifler üretir. Türkiye'de de önde gelen sanayi kuruluşları arasındadır."
After the last word, he closes his mouth and returns to the neutral pose.

PART 2 (15–30 s) – SILENT "TALKING" BODY LANGUAGE, LIPS SEALED:
No speech, no sound. The lips stay completely closed and still for the entire part; the mouth never opens, the jaw does not move. Only the upper face and head move as if he were explaining something: head turns left and right (up to about 15 degrees), gentle nods, slight head tilts, eyebrow raises, natural blinking every 3–5 seconds, subtle breathing. Ends in the neutral pose.

PART 3 (30–45 s) – LISTENING:
No speech, no sound. Lips closed and relaxed for the entire part. He listens attentively to someone off-camera: calmer and smaller head movements (up to about 10 degrees), slow occasional nods, a slight warm smile with closed lips, natural blinking every 3–5 seconds, subtle breathing. Ends in exactly the same neutral pose as the first frame.
```

**Notlar:**
- Konuşma aceleye gelirse son cümle çıkarılır.
- Araç tütün markası adlarını reddederse marka adları yerine "geleneksel sigara markaları ile dumansız alternatifler" yazılır.
- Kullanım: 1. bölüm konuşma kalitesi karşılaştırması içindir. 2. bölüm konuşurken kullanılacak altlıktır. 3. bölüm dinlerken kullanılacak altlıktır.

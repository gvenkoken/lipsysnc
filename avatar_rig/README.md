# avatar_rig

Tek bir portreyi (`inputs/portrait.png`) hareketlendirilebilir katmanlara ayırır.

```powershell
cd avatar_rig\scripts
..\..\viseme_analysis\.venv\Scripts\python a01_analyze.py   # yüz noktaları + bölge haritası
..\..\viseme_analysis\.venv\Scripts\python a02_matte.py     # kişi / arka plan ayrımı, temiz arka plan
..\..\viseme_analysis\.venv\Scripts\python a03_regions.py   # baş, saç, kaş, göz, iris, dudak sınırları
..\..\viseme_analysis\.venv\Scripts\python a04_layers.py    # katmanlar + alt dolgular -> layers/
..\..\viseme_analysis\.venv\Scripts\python a05_preview.py   # preview/ sayfaları
```

## Çıktı: `layers/`

Hepsi kaynakla aynı tuvalde (1086×1448), düz alfalı PNG. Alttan üste sıra dosya adındaki numaradır;
kutular, sabit noktalar (iris merkezleri, ağız çizgisi, baş ekseni) ve 478 yüz noktası `manifest.json` içindedir.

| Katman | İçerik |
|---|---|
| `00_background` | Kişi silinmiş temiz arka plan |
| `01_body` | Ceket, gömlek, boyun; boyun çenenin altına doğru uzatılmış |
| `02_head_skin` | Yüz ve kulak teni; saç altı, kaş, göz ve dudak yeri tenle dolu |
| `03/05_eyewhite_R/L` | Göz akı, iris silinmiş |
| `04/06_iris_R/L` | İris + göz bebeği, tam daire; göz akının alfasıyla kırpılır (`clip`) |
| `07/08_lashes_R/L` | Kirpikler ve kapak kenarı (ortası açık halka) |
| `09/10_brow_R/L` | Kaşlar |
| `11_lip_lower`, `12_lip_upper` | Alt ve üst dudak |
| `13_hair` | Saç, tel düzeyinde saydamlık |

`R` = kişinin sağı (görüntüde solda), `L` = kişinin solu.

Kural: bir alt katman yalnızca üstündeki katmanın tam opak olduğu yerde doldurulur; üst katmanların rengi kaynağın
kendisidir. Bu yüzden katmanlar sırayla üst üste konduğunda kaynak geri gelir, bir katman oynatıldığında da altından
temiz dolgu çıkar. `preview/recomposition.png` farkı, `preview/motion_test.png` oynatma sonucunu gösterir.

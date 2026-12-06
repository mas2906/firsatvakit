---
name: firsatvakti-seo-arastirma
description: FırsatVakti için günlük SEO araştırması. Türkiye'deki fırsat/fiyat karşılaştırma sitelerini gezer, anahtar kelime ve kampanya takvimini çıkarır, kendi sitenin teknik SEO durumunu ölçer ve dosyaya rapor yazar. Siteyi DEĞİŞTİRMEZ.
---

# FırsatVakti — SEO araştırması (salt okunur)

Amaç: firsatvakti.com için her gün güncel SEO fotoğrafı çıkarmak ve **yapılacak işleri öncelik sırasıyla** listelemek. Bu skill sitede hiçbir şeyi değiştirmez; uygulama `firsatvakti-seo-uygula` skill'inin işi.

## 1. Kendi sitenin teknik denetimi
Aşağıdakileri `curl` ile ölç (VPS'e `ssh firsatvakti-vps` ile de erişebilirsin):
- `https://firsatvakti.com/robots.txt` ve `/sitemap.xml`: toplam adres sayısı, tür dağılımı (`/product/`, `/deal/`, `/compare/`, `/blog/`), boyut (50.000 adres / 50 MB sınırı).
- Sitemap'ten rastgele ~20 adres (ürün, fırsat, blog) örnekle: HTTP kodu, `<title>`, `meta description`, `canonical`, `noindex`, `og:image`, JSON-LD türleri, ilk bayt süresi.
- Ana sayfa, `/dipte`, `/blog`: `h1` sayısı, `alt`'sız `img` sayısı, başlık uzunluğu (≤ 60), açıklama uzunluğu (≤ 160).
- **İnce içerik:** başlığı boş ya da fiyatı olmayan ürünler (`products.title` boş) sitemap'te mi? `/product/<id>` başlığı "Ürün bilgileri yükleniyor..." mı?
- Kapanmış (`expired`) fırsat sayfaları sitemap'te mi, ne dönüyor?
- Google Search Console verisi yok; erişim yoksa "veri yok" yaz, uydurma.

## 2. Türkiye'deki siteleri gez (rakip ve talep)
`web-fetch` ajanını kullan (WebSearch yalnız ABD sonuçları verir, Türkçe için sınırlı). Her gün şunlardan **en az 6 tanesini** gez; aynı siteleri sırayla döndür:
- Fiyat/fırsat: akakce.com, cimri.com, epey.com, donanimhaber.com/sicak-firsatlar, r10.net/sicak-firsatlar
- Mağaza kampanya sayfaları: trendyol.com, hepsiburada.com, amazon.com.tr, n11.com
- Haber/kampanya takvimi: webtekno.com, shiftdelete.net, bigpara.hurriyet.com.tr (kampanya tarihleri)
Her sitede şunları not et: ana sayfa ve kampanya başlıkları, `title`/`h1` kalıpları, kullanılan anahtar kelimeler, sayfa türleri (ör. "11.11 indirimleri", "fiyat geçmişi", "günün fırsatları"), olan ama FırsatVakti'de olmayan sayfa türleri.

## 3. Zamanlama ve talep
- Önümüzdeki 30 günde kampanya takvimi (Efsane Cuma/Black Friday, 11.11, Ramazan, okula dönüş, anneler/babalar günü vb.) ve platform kampanya tarihleri. **Kaynakların tarihleri çelişirse bunu açıkça yaz**, tahmin etme.
- Mevsimsel/anlık aranma potansiyeli yüksek sorgular (ör. "efsane cuma", "gerçek indirim", "fiyat geçmişi", "en ucuz fiyat").
- FırsatVakti'nin farkı: **fiyat geçmişine göre gerçek indirim**. Önerilen içerikler bu farkı öne çıkarsın.

## 4. Çıktı
`seo_raporlari/YYYY-MM-DD.md` dosyasına yaz (klasör yoksa oluştur). Biçim:
1. **Özet** (5 satır): bugünün en önemli 3 bulgusu.
2. **Teknik bulgular**: sorun, kanıt (adres/sayı), etki, önerilen düzeltme.
3. **Rakip/pazar notları**: gezilen site, ne görüldü.
4. **Takvim ve anahtar kelimeler**.
5. **Yapılacaklar listesi**: her madde için `GÜVENLİ` (teknik, uygulama skill'i yapabilir) ya da `İÇERİK` (taslak üretilir, onay gerekir) ya da `KARAR` (sahibine sorulmalı) etiketi, öncelik 1-5.
6. **Dünkü rapora göre değişim**: sayılar (ince sayfa, alt'sız resim, sitemap adedi) iyileşti mi?

## Kurallar
- Sayı uydurma; ölçemediğini "ölçülemedi" yaz.
- Kopyalama yapma: rakip metnini birebir alma, yalnız kalıpları ve konuları not et.
- Bot engelleyen siteyi tekrar tekrar zorlama; başka siteye geç ve raporda belirt.
- Kişisel veri, şifre, anahtar raporlara yazılmaz.

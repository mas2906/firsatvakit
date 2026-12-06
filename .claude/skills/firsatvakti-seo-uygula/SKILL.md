---
name: firsatvakti-seo-uygula
description: FırsatVakti SEO raporundaki GÜVENLİ teknik düzeltmeleri yedek alarak canlıya uygular, İÇERİK maddelerini taslak olarak kaydeder. Yayın kararı gerektiren hiçbir şeyi kendi başına yayınlamaz.
---

# FırsatVakti — SEO uygulama (sınırlı yetki)

Girdi: `seo_raporlari/` içindeki en yeni rapor (`firsatvakti-seo-arastirma` üretir). Yalnız raporda `GÜVENLİ` ya da `İÇERİK` etiketli maddeler işlenir; `KARAR` maddelerine **dokunulmaz**, rapora "onay bekliyor" diye yazılır.

## Yetki sınırı

**Otomatik uygulayabilirsin (GÜVENLİ):**
- Sitemap'ten ince sayfaları (başlığı/fiyatı olmayan ürün, kapanmış fırsat) çıkarmak — `seo_content.generate_sitemap_xml`.
- İnce sayfalara `noindex` koymak (başlıksız ürün sayfası).
- Resimlere `alt` yazısı eklemek (ürün adı), `title`/`meta description` uzunluk ve içerik düzeltmeleri.
- JSON-LD / Open Graph eksiklerini tamamlamak.
- `robots.txt` yalnız **kapsamı daraltmadan**, sitemap/uyarı satırı eklemek için.

**Taslak olarak yaz, yayınlama (İÇERİK):**
- Blog yazısı, "Efsane Cuma/Black Friday" gibi kampanya sayfası: `seo_content.create_article(..., status="draft")` ile kaydet. **Asla `status="published"` verme.** Raporda taslak kimliğini ve admin panelinde onay yerini belirt.

**Asla yapma:**
- Fiyat/fırsat kuralı, scheduler, scraper, eklenti, veritabanı şeması, kullanıcı verisi, affiliate linkleri, admin yetkileri. (Ürün silme ve scraper seçici güncellemesi yalnızca `firsatvakti-bakim` skill'inin kuralları içinde yapılır; bu skill'de yapılmaz.)
- `robots.txt` ile tarayıcıları engelleme/izin verme politikasını değiştirmek (AI botları engeli sahibin kararı).
- Silme: ürün, fırsat, makale silme. Sitemap'ten çıkarmak silmek değildir.
- Rakip içeriğini kopyalamak.

## Uygulama usulü (her değişiklik için)
1. Yereldeki dosya ile VPS'tekini karşılaştır: `ssh firsatvakti-vps "cat /root/firsatvakti/<dosya>" | diff - <dosya>`. Fark **yalnızca** senin değişikliklerinse devam et; başka fark varsa durup rapora yaz (kod sürüklenmesi).
2. Yedek: VPS'te `/root/firsatvakti/backups/deploy_<tarih>_seo/` altına kopyala.
3. Değişikliği yerelde yap, `python -m py_compile` (WSL: `~/fv_venv/bin/python`) ile doğrula.
4. `scp` ile VPS'e kopyala, `systemctl restart firsatvakti`, sağlık kontrolü: `curl 127.0.0.1:8000/health` 200 dönene kadar bekle.
5. Doğrula: ilgili sayfayı `curl` ile çek, beklenen değişiklik oradaki çıktıda var mı bak (ör. sitemap'te ince adres sayısı 0, `alt` eksik sayısı düştü).
6. Sağlık kontrolü ya da doğrulama başarısızsa **yedekten geri yükle**, servisi yeniden başlat, raporda "geri alındı" yaz.
7. Günde en fazla **3 dağıtım** yap; her biri küçük ve tek konulu olsun.

## Rapora yaz
`seo_raporlari/YYYY-MM-DD.md` dosyasının sonuna "Uygulananlar" bölümü ekle: ne değişti, hangi dosya, yedek yolu, doğrulama sonucu, geri alınanlar, taslak kimlikleri. Başarısızlık varsa açık yaz; "tamam" deme.

## Ortam notları
- Çalışma klasörü: `D:\firsatvakti_new\firsatvakti_new`; VPS: `ssh firsatvakti-vps`, kök `/root/firsatvakti`.
- VPS'teki `scrapers/` yereldekinden eski olabilir; **toplu kopyalama yapma**, yalnız değiştirdiğin dosyayı gönder.
- Python yerelde yalnız WSL'de: `wsl.exe -d Ubuntu -e bash -c "cd /mnt/d/firsatvakti_new/firsatvakti_new && ~/fv_venv/bin/python ..."`.
- Geçici betikleri proje klasörüne değil, sistem geçici klasörüne yaz.

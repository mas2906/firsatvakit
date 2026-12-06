#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SEO İçerik — makale, karşılaştırma, sitemap, meta tag — v2."""

import html
import re
from datetime import datetime
from typing import Optional


def create_article(db, title, body_html, author_id, category="rehber",
                   tags="", summary="", cover_image=None, product_ids=None,
                   group_ids=None, status="draft"):
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    slug = _slug(title)
    if db.execute("SELECT id FROM articles WHERE slug=?", (slug,)).fetchone():
        slug = f"{slug}-{int(datetime.utcnow().timestamp())%10000}"
    pub = now if status == "published" else None

    cur = db.execute("""INSERT INTO articles(slug,title,summary,body_html,cover_image,category,tags,
                        author_id,status,published_at,created_at,updated_at)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (slug,title,summary,body_html,cover_image,category,tags,author_id,status,pub,now,now))
    aid = cur.lastrowid
    for i, pid in enumerate(product_ids or []):
        db.execute("INSERT OR IGNORE INTO article_products(article_id,product_id,sort_order) VALUES(?,?,?)", (aid,pid,i))
    for i, gid in enumerate(group_ids or []):
        db.execute("INSERT OR IGNORE INTO article_products(article_id,group_id,sort_order) VALUES(?,?,?)",
                   (aid,gid,i+len(product_ids or [])))
    db.commit()
    return {"ok": True, "article_id": aid, "slug": slug}


def update_article(db, article_id, **kw):
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    allowed = ["title","summary","body_html","cover_image","category","tags","status"]
    sets, params = [], []
    for k, v in kw.items():
        if k in allowed and v is not None:
            sets.append(f"{k}=?"); params.append(v)
    if not sets: return {"ok": False}
    if kw.get("status") == "published":
        a = db.execute("SELECT published_at FROM articles WHERE id=?", (article_id,)).fetchone()
        if a and not a["published_at"]:
            sets.append("published_at=?"); params.append(now)
    sets.append("updated_at=?"); params.append(now); params.append(article_id)
    db.execute(f"UPDATE articles SET {','.join(sets)} WHERE id=?", params)
    db.commit()
    return {"ok": True}


def get_article_by_slug(db, slug):
    a = db.execute("SELECT a.*,u.username as author_name FROM articles a LEFT JOIN users u ON a.author_id=u.id WHERE a.slug=?", (slug,)).fetchone()
    if not a: return None
    r = dict(a)
    r["products"] = [dict(p) for p in db.execute("""
        SELECT ap.*,p.title,p.image_url,p.platform,p.source_url,
               (SELECT ph.price_value FROM price_history ph WHERE ph.product_id=p.id ORDER BY ph.id DESC LIMIT 1) as current_price
        FROM article_products ap LEFT JOIN products p ON ap.product_id=p.id WHERE ap.article_id=? ORDER BY ap.sort_order
    """, (a["id"],)).fetchall()]
    db.execute("UPDATE articles SET views=views+1 WHERE id=?", (a["id"],)); db.commit()
    return r


def list_articles(db, category=None, status="published", page=1, per_page=12):
    offset = (page-1)*per_page
    w, p = "WHERE 1=1", []
    if status: w += " AND a.status=?"; p.append(status)
    if category: w += " AND a.category=?"; p.append(category)
    rows = db.execute(f"SELECT a.*,u.username as author_name FROM articles a LEFT JOIN users u ON a.author_id=u.id {w} ORDER BY a.published_at DESC LIMIT ? OFFSET ?",
                      (*p, per_page, offset)).fetchall()
    total = db.execute(f"SELECT COUNT(*) FROM articles a {w}", p).fetchone()[0]
    return {"articles": [dict(r) for r in rows], "total": total, "page": page,
            "total_pages": max(1,(total+per_page-1)//per_page)}


def generate_comparison_data(db, group_id):
    g = db.execute("SELECT * FROM product_groups WHERE id=?", (group_id,)).fetchone()
    if not g: return None
    members = db.execute("""
        SELECT p.*,pgm.confidence,
               (SELECT ph.price_value FROM price_history ph WHERE ph.product_id=p.id ORDER BY ph.id DESC LIMIT 1) as current_price,
               (SELECT MIN(ph.price_value) FROM price_history ph WHERE ph.product_id=p.id) as min_price,
               (SELECT MAX(ph.price_value) FROM price_history ph WHERE ph.product_id=p.id) as max_price,
               (SELECT d.cart_discount FROM deals d WHERE d.product_id=p.id ORDER BY d.id DESC LIMIT 1) as cart_discount
        FROM product_group_members pgm JOIN products p ON pgm.product_id=p.id
        WHERE pgm.group_id=?
          AND (p.stock IS NULL OR p.stock != 'Stok Yok')
          AND p.platform NOT IN ('beymen','karaca')
        ORDER BY current_price ASC NULLS LAST
    """, (group_id,)).fetchall()
    products = [dict(m) for m in members]
    # Yalnızca Beymen/Karaca üyesi olan grup yok sayılır; görseli de onlardan gelmesin
    if not products and db.execute(
        "SELECT 1 FROM product_group_members m JOIN products p ON p.id=m.product_id "
        "WHERE m.group_id=? AND p.platform IN ('beymen','karaca') LIMIT 1", (group_id,)
    ).fetchone():
        return None
    priced = [p for p in products if p.get("current_price")]
    group = dict(g)
    if any(h in (group.get("image_url") or "") for h in ("karaca.com", "beymen.com")):
        group["image_url"] = next((p["image_url"] for p in products if p.get("image_url")), None)
    # ~%24 grubun adı boş — şablondaki |truncate None'da patlıyor ve sayfa 500
    # dönüyordu. İlk ürünün başlığını ad olarak kullan.
    if not group.get("name"):
        group["name"] = next((p["title"] for p in products if p.get("title")), None) or "Ürün"
    return {"group": group, "products": products,
            "cheapest": min(priced, key=lambda x: x["current_price"]) if priced else None,
            "expensive": max(priced, key=lambda x: x["current_price"]) if priced else None,
            "platform_count": len(set(p["platform"] for p in products))}


def _cut(text: str, n: int) -> str:
    """Başlığı kelime ortasından değil, son boşluktan keser ("Kırmız" yerine "Kırmızı"
    kelimesini tamamen atar).
    2026-11-27 rapor bulgusu: bazı ürün başlıkları scraper'dan HTML-entity'si zaten
    kaçışlı geldiği için ("Jack &amp; Jones") Jinja'nın otomatik escape'i ile birleşince
    <title>/<meta description> içinde "&amp;amp;" olarak ikinci kez kaçışlanıyordu ve
    bütçe hesabı da bu fazladan karakterleri sayıyordu. html.unescape burada tek
    kaçışa indirip hem görünümü hem karakter bütçesini düzeltiyor.
    2026-12-05 rapor bulgusu: bütçe (n) ilk kelimenin kendisinden küçükse `rsplit`
    boşluk bulamıyor ve fonksiyon kelimeyi ortasından, işaretsiz kesiyordu
    (örn. "Performance" → "Performanc"). Bu durumda artık son karakter yerine
    "…" konuyor (bütçe aynı kalıyor, görünüm kelimenin kesildiğini belli ediyor)."""
    text = html.unescape(text or "").strip()
    if n <= 0:
        return ""
    if len(text) <= n:
        return text
    head = text[:n]
    # Kelime tam n'de bitiyorsa (bir sonraki karakter boşluk) tam kelime korunur
    # (A/B test bulgusu: "Gazelle" tam 7 karakterse ve bütçe 7 ise bu olmadan
    # gereksiz yere "Gazell…" üretiliyordu).
    if text[n] == " ":
        cut = head.rstrip(" -–—,;:/(&")
        if cut:
            return cut
    if " " in head:
        cut = head.rsplit(" ", 1)[0].rstrip(" -–—,;:/(&")
        if cut:
            return cut
    # İlk kelime bile bütçeyi aşıyor: ortadan kesmek yerine "…" ekle.
    if n <= 1:
        return text[:n]
    return text[: n - 1].rstrip(" -–—,;:/(&") + "…"


def _loc(platform_name: str) -> str:
    """Bulunma eki: Amazon'da, Trendyol'da, Hepsiburada'da ama N11'de."""
    return "'de" if platform_name.lower() in ("n11", "beymen") else "'da"


def _title_cut(prefix: str, text: str, suffix: str, limit: int = 60) -> str:
    """prefix + kesilmiş(text) + suffix toplamı `limit` karakteri aşmasın
    (2026-11-24: sabit ek + tam başlık toplamı 60'ı sistematik aşıyordu).
    2026-12-05 rapor bulgusu: alttaki `max(10, ...)` tabanı, ek (suffix) zaten
    ≥51 karakter olduğunda (örn. karşılaştırma sayfalarının "En Ucuz Fiyat
    Karşılaştırma (N Mağaza) | FırsatVakti" eki, 53 karakter) toplamı 60'ın
    üstüne taşıyordu — örneklenen 500 karşılaştırma sayfasının %26'sı (130/500)
    60 karakteri aşıyordu (VPS canlı veri, bkz. rapor §Teknik bulgular).
    Taban kaldırıldı; artık toplam asla `limit`'i aşmıyor (metin kısmı çok
    kısaldığında `_cut` üstteki "…" uzantısıyla bunu belirtiyor)."""
    budget = max(0, limit - len(prefix) - len(suffix))
    return f"{prefix}{_cut(text, budget)}{suffix}"


def build_meta_tags(page_type, data=None):
    d = data or {}
    if page_type == "deal":
        t = d.get("title") or "Fırsat"; pct = d.get("discount_pct") or 0; pl = (d.get("platform") or "").title()
        new_p = d.get("new_price"); old_p = d.get("old_price")
        price_str = f"{new_p:.0f} TL (Normal: {old_p:.0f} TL). " if new_p and old_p else ""
        if d.get("active"):
            prefix, suffix = f"%{pct:.0f} İndirim: ", " En Ucuz Fiyatı | FırsatVakti"
            desc = (f"{_cut(t, 70)} {pl}{_loc(pl)} %{pct:.0f} indirimde! {price_str}"
                    f"En ucuz fiyatı, fiyat geçmişi ve anlık indirim bildirimi FırsatVakti'de.")
        else:
            # Süresi dolmuş fırsat: "%X İndirim" vaadi yanıltıcı olur, sayfa artık
            # fiyat geçmişi kaydı olarak değerli (2026-11-23/24 rapor bulgusu).
            prefix, suffix = "Sona Erdi: ", " Fiyat Geçmişi | FırsatVakti"
            desc = (f"{_cut(t, 70)} fırsatı sona erdi. {pl}{_loc(pl)}ki fiyat geçmişini incele, "
                    f"fiyat yeniden düşünce anlık indirim bildirimi al, FırsatVakti'de.")
        return {"title": _title_cut(prefix, t, suffix, 60),
                "description": _cut(desc, 160),
                "og_image": d.get("image_url") or "",
                "og_type": "product"}
    if page_type == "product":
        t = d.get("title") or "Ürün"; pl = (d.get("platform") or "").title()
        desc = (f"{_cut(t, 80)} en ucuz fiyatı, {pl} fiyat geçmişi ve özellikleri. "
                f"Fiyat düşünce anlık indirim bildirimi al.")
        return {"title": _title_cut("", t, " En Ucuz Fiyatı ve Fiyat Geçmişi | FırsatVakti", 60),
                "description": _cut(desc, 160),
                "og_image": d.get("image_url") or ""}
    if page_type == "comparison":
        n = d.get("name") or "Karşılaştırma"; pc = d.get("platform_count") or 0
        if pc < 2:
            # 2'den az üyeli gruplar zaten noindex (2026-11-28 rapor bulgusu) ama
            # "(0 Mağaza)"/"(1 Mağaza)" gibi yanıltıcı sayı doğrudan/sosyal
            # paylaşımdaki başlıkta hâlâ görünüyordu (2026-11-28 rapor, madde 5'te
            # not edilmişti) — bugün (2026-11-29) sayı kaldırılıp nötr başlığa
            # çevrildi.
            suffix = " Fiyatı ve Fiyat Geçmişi | FırsatVakti"
            desc = (f"{_cut(n, 90)} fiyatı ve fiyat geçmişi. Yeni mağaza eklendiğinde "
                    f"burada fiyat karşılaştırması görünecek.")
        else:
            suffix = f" En Ucuz Fiyat Karşılaştırma ({pc} Mağaza) | FırsatVakti"
            desc = (f"{_cut(n, 70)} en ucuz nerede? Amazon, Trendyol, Hepsiburada ve N11 fiyatlarını "
                    f"karşılaştır, fiyat geçmişini gör, en uygun fiyata al.")
        return {"title": _title_cut("", n, suffix, 60),
                "description": _cut(desc, 160),
                "og_image": d.get("image_url") or ""}
    if page_type == "article":
        # 2026-11-26 rapor bulgusu: blog_detail.html şablonu <title>/og:title'ı
        # {{ article.title }} — FırsatVakti Blog ile kendi üretiyordu (bu meta.title'ı
        # hiç kullanmıyordu); o sabit ek + tam başlık toplamı 60'ı HER makalede
        # (29/29) aşıyordu ve kelime ortasından kesilebiliyordu. Şablon artık
        # {{ meta.title }} kullanıyor; burada da product/deal/comparison'daki
        # _title_cut/_cut deseniyle 60 karakter bütçesi garanti ediliyor.
        return {"title": _title_cut("", d.get("title") or "", " | FırsatVakti Blog", 60),
                "description": _cut(d.get("summary") or "", 160), "og_image": d.get("cover_image") or "",
                "og_type": "article"}
    if page_type == "index":
        platform_names = {"amazon": "Amazon", "trendyol": "Trendyol", "hepsiburada": "Hepsiburada", "n11": "N11"}
        pl = platform_names.get(d.get("platform") or "")
        page = d.get("page") or 1
        suffix = f" — Sayfa {page}" if page > 1 else ""
        if pl:
            return {"title": f"{pl} İndirimleri, Kampanyaları ve Günün Fırsatları{suffix} | FırsatVakti",
                    "description": (f"{pl}{_loc(pl)}ki anlık indirimler, sıcak fırsatlar ve kampanyalar. "
                                    f"Fiyat geçmişiyle doğrulanmış gerçek indirimler, en ucuz fiyatlar ve ücretsiz fiyat takibi.")[:160],
                    "og_image": ""}
        return {"title": f"Anlık İndirimler ve Günün Fırsatları{suffix} | FırsatVakti",
                "description": _cut(
                    "Amazon, Trendyol, Hepsiburada ve N11'deki anlık indirimler, sıcak fırsatlar ve kampanyalar. "
                    "Fiyat geçmişi, en ucuz fiyat ve ücretsiz Telegram/WhatsApp indirim bildirimi.", 160),
                "og_image": ""}
    return {"title": "FırsatVakti — En Ucuz Fiyatlar, Gerçek İndirimler",
            "description": "Amazon, Trendyol, Hepsiburada, N11 fiyat takibi ve karşılaştırma. Ücretsiz fırsat bildirimi.",
            "og_image": ""}


def generate_sitemap_xml(db, domain="https://firsatvakti.com"):
    from xml.sax.saxutils import escape
    urls = [
        {"loc": f"{domain}/", "priority": "1.0", "changefreq": "hourly"},
        *({"loc": f"{domain}/?platform={pl}", "priority": "0.9", "changefreq": "hourly"}
          for pl in ("amazon", "trendyol", "hepsiburada", "n11")),
        {"loc": f"{domain}/dipte", "priority": "0.9", "changefreq": "hourly"},
        {"loc": f"{domain}/blog", "priority": "0.7", "changefreq": "daily"},
        *({"loc": f"{domain}/{pg}", "priority": "0.3", "changefreq": "yearly"}
          for pg in ("about", "faq", "contact", "privacy", "terms")),
    ]
    # Deal sayfaları — ürün başına SADECE en yeni deal (deal.html canonical'ı da
    # oraya işaret ediyor; eski deal id'leri aynı ürünün kopya sayfaları).
    # 'expired' da dahil: süresi dolmuş fırsat, fiyat geçmişi sayfası olarak değerli.
    for d in db.execute("""
        SELECT d.id, d.created_at, d.active FROM deals d
        JOIN (SELECT product_id, MAX(id) AS max_id FROM deals
              WHERE status IN ('approved','expired') GROUP BY product_id) l ON l.max_id = d.id
        ORDER BY d.id DESC LIMIT 5000
    """).fetchall():
        urls.append({"loc": f"{domain}/deal/{d['id']}", "lastmod": (d["created_at"] or "")[:10],
                     "priority": "0.9" if d["active"] else "0.5",
                     "changefreq": "daily" if d["active"] else "weekly"})
    # Karşılaştırma sayfaları
    # 2026-12-06 raporu: LIMIT 5000 iken ≥2 üyeli grup sayısı 10.265'e çıkmıştı,
    # en eski 5.265 geçerli karşılaştırma sayfası sitemap dışında kalıyordu.
    # Tavan 11.000'e çıkarıldı (bugünkü sayıya ~%7 pay); toplam sitemap bütçesi
    # (50.000 adres / 50 MB) hâlâ bol: ürün+karşılaştırma tavanları aynı anda
    # dolsa bile toplam ~45.600 adres / tahmini ~6,5 MB.
    for g in db.execute("SELECT pg.id,pg.updated_at FROM product_groups pg WHERE (SELECT COUNT(*) FROM product_group_members m JOIN products mp ON mp.id=m.product_id WHERE m.group_id=pg.id AND mp.platform NOT IN ('beymen','karaca'))>=2 ORDER BY pg.id DESC LIMIT 11000").fetchall():
        urls.append({"loc": f"{domain}/compare/{g['id']}", "lastmod": (g["updated_at"] or "")[:10], "priority": "0.7", "changefreq": "weekly"})
    # Ürün sayfaları — deal'ı olan ürünler /deal/{id}'ye redirect ediyor, sitemap'e
    # redirect eden URL koymak Search Console'da "Yönlendirmeli sayfa" hatası üretir
    # Not: başlığı <12 karakter olan ürünler (routers/products.py'de noindex,
    # 2026-11-24 raporu) burada da dışlanıyor — 2026-11-25 raporu: bu eşik önceden
    # yalnız noindex'te vardı, sitemap'te değildi; noindex sayfa sitemap'te listelenip
    # crawl bütçesi harcıyordu, eşik burada da eşitlendi.
    # 2026-12-06 raporu: LIMIT 30000 iken uygun ürün sayısı 32.137'ye çıkmıştı,
    # en eski 2.137 geçerli ürün sayfası sitemap dışında kalıyordu. Tavan
    # 34.000'e çıkarıldı (bugünkü sayıya pay); toplam bütçe notu yukarıda.
    for p in db.execute("""
        SELECT p.id, p.last_seen_at FROM products p
        WHERE p.title IS NOT NULL AND length(trim(p.title)) >= 12
          AND p.platform NOT IN ('beymen','karaca')
          AND NOT EXISTS (SELECT 1 FROM deals d WHERE d.product_id = p.id
                          AND d.status IN ('approved','expired'))
        ORDER BY p.id DESC LIMIT 34000
    """).fetchall():
        urls.append({"loc": f"{domain}/product/{p['id']}", "lastmod": (p["last_seen_at"] or "")[:10], "priority": "0.6", "changefreq": "daily"})
    # Blog makaleleri
    for a in db.execute("SELECT slug,published_at FROM articles WHERE status='published' LIMIT 2000").fetchall():
        urls.append({"loc": f"{domain}/blog/{a['slug']}", "lastmod": (a["published_at"] or "")[:10], "priority": "0.6", "changefreq": "monthly"})

    xml = '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
    for u in urls:
        xml += f'  <url><loc>{escape(u["loc"])}</loc>'
        if u.get("lastmod"): xml += f'<lastmod>{u["lastmod"]}</lastmod>'
        if u.get("changefreq"): xml += f'<changefreq>{u["changefreq"]}</changefreq>'
        xml += f'<priority>{u.get("priority","0.5")}</priority></url>\n'
    return xml + '</urlset>'


def _slug(title):
    tr = str.maketrans({"ç":"c","ğ":"g","ı":"i","ö":"o","ş":"s","ü":"u","Ç":"c","Ğ":"g","İ":"i","Ö":"o","Ş":"s","Ü":"u"})
    s = title.lower().translate(tr)
    s = re.sub(r'[^a-z0-9\s-]', '', s)
    return re.sub(r'[\s-]+', '-', s).strip('-')[:80]

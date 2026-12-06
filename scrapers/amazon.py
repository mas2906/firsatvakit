#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Amazon.com.tr scraper

Katman mimarisi:
  0) crawlee PlaywrightCrawler (browserforge stealth)

Selektörler amazon_tr_scraper.py referansından alınmıştır.

curl_cffi ön-denemesi kaldırıldı (trendyol ile aynı gerekçe): iki katmanı
sıralı denemek gereksiz gecikme + fazladan istek (ban yüzeyi) ekliyordu.
"""

import asyncio
import json
import logging
import random
import re
from typing import Optional

from bs4 import BeautifulSoup

from scrapers.crawlee_base import PRICE_ONLY, price_filter, crawlee_pw_scrape, _warmup_navigation
from scrapers.utils import parse_price_tr_clean, normalize_image_url

from scrapers.amazon_parse import (  # noqa: F401  ayrıştırma amazon_parse.py'ye taşındı (2026-11-15)
    _az_is_blocked, _az_block_kind, _az_is_notfound, _az_parse,
)

log = logging.getLogger("scraper.amazon")



# ── Katman 0: Playwright ───────────────────────────────────────────────────────
def _az_is_age_gate(page, html: str) -> bool:
    return ("/black-curtain/" in (page.url or "")
            or 'id="black-curtain-yes-button"' in html)


async def _az_pass_age_gate(page) -> Optional[str]:
    """Yaş sayfasında "Evet"e basar, ürün sayfasının HTML'ini döndürür."""
    try:
        async with page.expect_navigation(wait_until="domcontentloaded", timeout=20000):
            await page.click("#black-curtain-yes-button a", timeout=5000)
    except Exception:
        # Düğme bulunamazsa ya da tıklama gezinme başlatmazsa bağlantının kendisine git
        try:
            href = await page.get_attribute("#black-curtain-yes-button a", "href", timeout=2000)
            if not href:
                return None
            await page.goto("https://www.amazon.com.tr" + href if href.startswith("/") else href,
                            wait_until="domcontentloaded", timeout=20000)
        except Exception:
            return None
    try:
        await page.wait_for_selector(
            "#corePriceDisplay_desktop_feature_div, #corePrice_feature_div, "
            "#apex_offerDisplay_desktop, #productTitle",
            timeout=6000,
        )
    except Exception:
        pass
    log.info("Amazon yas sayfasi gecildi: %s", page.url)
    return await page.content()


async def _az_pw_handler(page, url: str) -> Optional[dict]:
    # 2026-11-05 (kullanıcı isteği): Ekim'deki eski davranış geri alındı — ürüne
    # gitmeden önce ana sayfaya ısınma ziyareti. Kalıcı tarayıcı yolunda Amazon
    # kendi navigasyonunu yapar (_SELF_NAVIGATING), sayfa burada henüz boştur.
    # 2026-11-06 (kullanıcı isteği): fiyat taramasında ısınma ve kaydırma yok.
    fast = PRICE_ONLY.get()
    if not fast:
        await _warmup_navigation(page, "https://www.amazon.com.tr")
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
    except Exception:
        pass
    # 2026-11-14 (kullanıcı isteği): sayfa tam gelmeden okunmasın. Eskiden başlık görünür
    # görünmez (en fazla 6 sn) okunuyordu; artık fiyat/stok kutusu ya da Amazon'un kontrol
    # veya yaş sayfası belirene kadar en fazla 15 sn beklenir.
    try:
        await page.wait_for_selector(
            "#corePriceDisplay_desktop_feature_div, #corePrice_feature_div, "
            "#apex_offerDisplay_desktop, #apex_desktop, #availability, #outOfStock, "
            "#buybox-see-all-buying-choices, #black-curtain-warning, "
            "form[action*='validateCaptcha'], a[href*='/ref=cs_503_link']",
            timeout=15000,
        )
    except Exception:
        pass
    try:
        if await page.locator("#productTitle").count() and not await page.locator(
                "#corePriceDisplay_desktop_feature_div, #corePrice_feature_div, #apex_desktop, "
                "#availability, #outOfStock, #buybox-see-all-buying-choices").count():
            # Başlık geldi ama satın alma kutusu henüz yok: sayfanın tamamını bekle
            await page.wait_for_load_state("load", timeout=10000)
    except Exception:
        pass
    if not fast:
        await asyncio.sleep(random.uniform(0.3, 0.7))
        try:
            await page.mouse.wheel(0, random.randint(250, 500))
            await asyncio.sleep(0.3)
        except Exception:
            pass

    # ASIN redirect tespiti (curl katmanındaki kontrolün Playwright karşılığı) —
    # olmadan Amazon bir ürünü başka bir ASIN'e birleştirdiğinde, yanlış ürünün
    # verisi asıl istenen product_id altına kaydedilebiliyordu.
    html = await page.content()
    if not html or len(html) < 3000:
        return None
    # Yetişkin içerik uyarı kapısı (/black-curtain): Amazon "18 yaşından büyük müsünüz?"
    # diye sorar. 2026-11-14 (kullanıcı isteği, kullanıcı 18 yaş üstü): "Evet"e basılır,
    # Amazon bir çerez kaydedip ürüne döner. Bot doğrulaması değildir; ürünü yanlış
    # kategoriye konmuş su/LEGO/vantilatör gibi ürünler de bu kapıya takılıyordu.
    # Fırsatlar zaten elle onaylandığı için gerçekten yetişkin ürünü yayına çıkmaz.
    if _az_is_age_gate(page, html):
        html = await _az_pass_age_gate(page)
        if not html or _az_is_age_gate(page, html):
            return {"error": "yas_kapisi: Amazon yetiskin icerik uyarisi gecilemedi"}
    # Engel kontrolü ASIN kontrolünden ÖNCE: doğrulama sayfası farklı bir URL'de
    # (/errors/validateCaptcha) açılınca eskiden "ASIN yok → not_found" deniyor ve
    # VPS ürünü ölü link diye ANINDA siliyordu.
    if _az_is_blocked(html):
        # Ayrı işaretle: eskiden "veri yok"la karışıyor, hatanın hızdan (engel)
        # mi sayfadan (fiyat okunamadı) mı geldiği anlaşılmıyordu.
        # Sayfa boyutu da yazılır: kontrol sayfası ~4 KB'lık TAM bir sayfadır (yarım
        # yüklenmiş ürün sayfası değil); ürün sayfası 1-2 MB'tır. 2026-11-14.
        return {"blocked": f"amazon engel ara sayfasi ({_az_block_kind(html)}, {len(html) // 1024} KB)"}
    if _az_is_notfound(html):
        return {"not_found": True}

    # ASIN yönlendirmesi: Amazon ürünü başka ASIN'e birleştirdiyse yanlış ürünün
    # verisi kaydedilmesin. Anında silme yerine "removed" — VPS 2 teyitte siler
    # (varyant/bölge yönlendirmesi tek seferlik olabiliyor).
    asin_m = re.search(r"/dp/([A-Z0-9]{10})", url)
    if asin_m and asin_m.group(1) not in (page.url or "") and asin_m.group(1) not in html[:200000]:
        return {"removed": True, "final_url": page.url}
    return await asyncio.to_thread(_az_parse, html)


# ── Ana fonksiyon ─────────────────────────────────────────────────────────────
async def scrape_amazon(url: str, price_only: bool = False,
                         cached_image: Optional[str] = None) -> Optional[dict]:
    # RL.wait() artık çağıran (local_scraper.process_job) tarafında, dış
    # timeout'un DIŞINDA yapılıyor — bkz. crawlee_base.RL üzerindeki not.
    # 78→100 sn (2026-11-14): sayfa bekleme 6→15 sn + tam yükleme 10 sn + yaş kapısı
    data = await crawlee_pw_scrape(url, "amazon", _az_pw_handler, timeout=100)
    if data and (data.get("dead_url") or data.get("not_found")):
        return data
    return price_filter(data, price_only, cached_image) if data else None

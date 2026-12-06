#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Fırsat mesajı yayıncısı (Telegram + WhatsApp metni). 2026-11-19'da sıfırdan yeniden yazıldı.

Tek kaynak: build_deal_message() — Telegram kanalı, WhatsApp ve admin paylaşım penceresi AYNI
içeriği kullanır; yalnız işaretleme farklıdır (fmt="html" Telegram, fmt="wa" WhatsApp).

- Admin botu : onay bekleyen / ek indirim gelen fırsatı adminin özel sohbetine gönderir
- Kanal botu : onaylanan fırsatı kanala ve abonelere gönderir
"""
import asyncio
import html
import logging
import os

import httpx

log = logging.getLogger("telegram_pub")

ADMIN_TOKEN = os.getenv("TG_ADMIN_TOKEN", "")
ADMIN_CHAT_ID = os.getenv("TG_ADMIN_CHAT_ID", "")
CHANNEL_TOKEN = os.getenv("TG_CHANNEL_TOKEN", "")
CHANNEL_ID = os.getenv("TG_CHANNEL_ID", "")
DOMAIN = os.getenv("SITE_URL", "https://firsatvakti.com")

PLATFORM_EMOJI = {"amazon": "🟠", "trendyol": "🔴", "n11": "🟣", "hepsiburada": "🟡"}
_PLATFORM_ALIASES = {
    "hb": "hepsiburada", "hepsi_burada": "hepsiburada", "hepsiburada.com": "hepsiburada",
    "hepsi burada": "hepsiburada", "hepsıburada": "hepsiburada",
}


# ── Yardımcılar ───────────────────────────────────────────────────────────────
def normalize_platform(value: str) -> str:
    p = (value or "").strip().lower()
    return _PLATFORM_ALIASES.get(p, p)


def _fmt_price(v) -> str:
    """1234.5 → "1.234,50 TL"."""
    if v is None:
        return "–"
    return f"{v:,.2f} TL".replace(",", "X").replace(".", ",").replace("X", ".")


def stock_qty_text(product: dict) -> str:
    """Stok adedi metni: "78 adet" / az kaldıysa "Son 3 ürün". Adet yoksa ya da stok dışıysa boş."""
    qty = product.get("stock_qty")
    if product.get("stock") == "Stok Yok" or not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        return ""
    return f"Son {qty} ürün" if qty <= 5 else f"{qty:,} adet".replace(",", ".")


class _Markup:
    """Biçime göre kaçış / kalın / üstü çizili. html → Telegram, wa → WhatsApp."""

    def __init__(self, fmt: str):
        self.wa = fmt == "wa"

    def esc(self, t: str) -> str:
        return t if self.wa else html.escape(t)

    def b(self, t: str) -> str:
        return f"*{t}*" if self.wa else f"<b>{t}</b>"

    def s(self, t: str) -> str:
        return f"~{t}~" if self.wa else f"<s>{t}</s>"


def _extra_lines(product: dict, m: _Markup) -> str:
    """Sepet fiyatı notu, stok, satıcı, barkod — bilinmeyen satır hiç eklenmez."""
    out = ""
    if product.get("cart_discount"):
        out += f"🛒 {m.b('Sepette fiyat')} — sepete ekleyince bu fiyata düşer\n"
    stock = stock_qty_text(product)
    if stock:
        out += f"📦 Stok: {m.b(stock)}\n"
    seller = (product.get("seller") or "").strip()
    if seller:
        out += f"🏪 Satıcı: {m.b(m.esc(seller[:60]))}\n"
    barcode = (product.get("barcode") or "").strip()
    if barcode:
        out += f"🔢 Barkod: {m.esc(barcode)}\n"
    return out


# ── Tek mesaj şablonu ─────────────────────────────────────────────────────────
def build_deal_message(product: dict, new_price: float, old_price: float, pct: float,
                       short_slug: str, fmt: str = "html") -> str:
    """Kanal / abone / WhatsApp / paylaşım penceresi mesajı. Link ham adres: kopyalanınca kaybolmaz."""
    m = _Markup(fmt)
    emoji = PLATFORM_EMOJI.get(normalize_platform(product.get("platform")), "🛒")
    title = m.esc((product.get("title") or "").strip()[:80])

    rating_line = ""
    rating = product.get("rating")
    if rating:
        rating_line = f"\n{'⭐' * round(rating)} {m.b(f'{rating:.1f}')}"
        if product.get("review_count"):
            rating_line += f" ({product['review_count']:,} yorum)"

    head = "Fiyat Düştü!" + (f" %{pct:.0f} İndirim" if pct else "")
    return (
        f"{emoji} {m.b(head)}\n\n"
        f"🛍 {m.b(title)}{rating_line}\n\n"
        f"💰 {m.s(_fmt_price(old_price))} → 🔥 {m.b(_fmt_price(new_price))}\n"
        f"{_extra_lines(product, m)}\n"
        f"🔗 {DOMAIN}/go/{short_slug}\n"
        f"──────────────────\n"
        f"🌐 firsatvakti.com"
    )


# ── Gönderim ──────────────────────────────────────────────────────────────────
async def _download_image(client: httpx.AsyncClient, url: str) -> bytes | None:
    """Görseli indir — Amazon CDN hotlink korumasına karşı Referer ekler."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Referer": "https://www.amazon.com.tr/",
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    }
    try:
        r = await client.get(url, headers=headers, follow_redirects=True, timeout=10)
        if r.status_code == 200 and len(r.content) > 1000:
            return r.content
    except Exception as e:
        log.debug(f"[tg] görsel indirilemedi: {e}")
    return None


async def _send(token: str, chat_id: str, text: str, image_url: str = None) -> bool:
    """Telegram'a gönder. Görsel varsa önce indirip yükler, olmazsa URL ile dener, olmazsa yalnız metin."""
    if not token or not chat_id:
        return False
    base = f"https://api.telegram.org/bot{token}"
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            if image_url:
                img = await _download_image(client, image_url)
                if img:
                    r = await client.post(
                        f"{base}/sendPhoto",
                        data={"chat_id": chat_id, "caption": text, "parse_mode": "HTML"},
                        files={"photo": ("photo.jpg", img, "image/jpeg")})
                    if r.status_code == 200:
                        return True
                    log.warning(f"[tg] sendPhoto/yükleme başarısız ({r.status_code}): {r.text[:200]}")
                r = await client.post(
                    f"{base}/sendPhoto",
                    json={"chat_id": chat_id, "photo": image_url, "caption": text, "parse_mode": "HTML"})
                if r.status_code == 200:
                    return True
                log.warning(f"[tg] sendPhoto/url başarısız ({r.status_code}), yalnız metin deneniyor")
            r = await client.post(
                f"{base}/sendMessage",
                json={"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                      "disable_web_page_preview": True})
            if r.status_code == 200:
                return True
            log.warning(f"[tg] sendMessage başarısız ({r.status_code}): {r.text[:200]}")
    except Exception as e:
        log.warning(f"[tg] gönderim hatası: {e}")
    return False


# ── Admin bildirimleri ────────────────────────────────────────────────────────
def _admin_block(product: dict, new_price: float, old_price: float, pct: float, pct_label: str) -> str:
    m = _Markup("html")
    platform = normalize_platform(product.get("platform"))
    emoji = PLATFORM_EMOJI.get(platform, "🛒")
    title = m.esc((product.get("title") or "Başlık yok").strip()[:80])
    return (
        f"{emoji} {m.b(platform.capitalize())}\n"
        f"🛍 {m.b(title)}\n\n"
        f"💰 {m.s(_fmt_price(old_price))} → 🔥 {m.b(_fmt_price(new_price))}\n"
        f"📉 {m.b(f'%{pct:.0f} {pct_label}')}\n"
        f"{_extra_lines(product, m)}"
    )


async def notify_pending_approval(deal_id: int, product: dict, new_price: float, old_price: float,
                                  pct: float, pending_count: int):
    """Onay bekleyen fırsatı adminin özel sohbetine gönderir."""
    if not ADMIN_TOKEN or not ADMIN_CHAT_ID:
        log.warning("[tg] TG_ADMIN_TOKEN veya TG_ADMIN_CHAT_ID eksik")
        return
    msg = (
        "🔔 <b>Yeni Fırsat Onay Bekliyor!</b>\n\n"
        + _admin_block(product, new_price, old_price, pct, "indirim")
        + f"\n👉 <a href='{DOMAIN}/admin'>Admin Paneli'nde Onayla ↗</a>\n"
        "──────────────────\n"
        f"<i>Toplam {pending_count} ürün onay bekliyor</i>"
    )
    await _send(ADMIN_TOKEN, ADMIN_CHAT_ID, msg, product.get("image_url"))


async def notify_approved_deal_update(deal_id: int, product: dict, new_price: float,
                                      old_price: float, pct: float):
    """Yayındaki fırsatta ek indirim olunca admine bildirir."""
    if not ADMIN_TOKEN or not ADMIN_CHAT_ID:
        return
    msg = (
        "🏷 <b>[DEAL] Yayındaki Fırsatta Ek İndirim!</b>\n\n"
        + _admin_block(product, new_price, old_price, pct, "ek indirim")
        + f"\n🔗 <a href='{DOMAIN}/deal/{deal_id}'>Deal Sayfasına Git ↗</a>\n"
        "──────────────────\n"
        "<i>Bu ürün zaten yayında — fiyat daha da düştü</i>"
    )
    await _send(ADMIN_TOKEN, ADMIN_CHAT_ID, msg, product.get("image_url"))


async def send_admin_alert(message: str):
    """Admin'e serbest metin uyarısı."""
    if ADMIN_TOKEN and ADMIN_CHAT_ID:
        await _send(ADMIN_TOKEN, ADMIN_CHAT_ID, f"⚠️ <b>FırsatVakti Uyarı</b>\n\n{message}")


# ── Yayın ─────────────────────────────────────────────────────────────────────
async def publish_deal(db, deal_id: int, product: dict, new_price: float, old_price: float,
                       pct: float, short_slug: str):
    """1) kanala yayınla  2) aboneleri bildir  3) fiyat alarmlarını tetikle."""
    msg = build_deal_message(product, new_price, old_price, pct, short_slug)
    image_url = product.get("image_url")
    platform = normalize_platform(product.get("platform"))

    channel_sent = False
    if CHANNEL_TOKEN and CHANNEL_ID:
        channel_sent = await _send(CHANNEL_TOKEN, CHANNEL_ID, msg, image_url)
    else:
        log.warning("[tg] kanal token/id eksik")

    # Başarılı kanal yayını 24 saatlik tekrar-önleme günlüğüne yazılır
    if channel_sent and product.get("id"):
        try:
            from datetime import datetime
            db.execute(
                "INSERT INTO deal_publish_log(product_id,discount_pct,published_at,deal_id) VALUES(?,?,?,?)",
                (product["id"], round(pct), datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), deal_id))
        except Exception as e:
            log.warning(f"[tg] yayın günlüğü hatası: {e}")

    subs = db.execute(
        "SELECT chat_id, min_discount_pct, platforms FROM tg_subscriptions "
        "WHERE active=1 AND CAST(min_discount_pct AS REAL) <= ?", (pct,)).fetchall()
    tasks = []
    for sub in subs:
        # Admin fırsatı onaylarken zaten görüyor; bot sohbetine kopya gitmesin
        if ADMIN_CHAT_ID and str(sub["chat_id"]) == str(ADMIN_CHAT_ID):
            continue
        plats = [normalize_platform(x) for x in (sub["platforms"] or "amazon,trendyol,n11,hepsiburada").split(",")]
        if platform in plats:
            tasks.append(_send(CHANNEL_TOKEN, sub["chat_id"], msg, image_url))
    if tasks:
        results = await asyncio.gather(*tasks, return_exceptions=True)
        log.info(f"[tg] abone bildirimi {sum(1 for r in results if r is True)}/{len(tasks)} başarılı")

    db.execute("UPDATE deals SET active=1 WHERE id=?", (deal_id,))
    db.commit()

    try:   # yeni tema: anahtar kelimeli fiyat alarmları — yayın akışını asla bozmasın
        from price_alerts import notify_price_alerts
        await notify_price_alerts(db, deal_id, product, new_price, old_price, pct)
    except Exception as e:
        log.warning(f"[alarm] fiyat alarmı kontrolü hatası: {e}")

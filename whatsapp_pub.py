#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WhatsApp yayıncısı (Meta WhatsApp Business API) — 2026-11-19'da sıfırdan yeniden yazıldı.
Onaylanan fırsatı WA_TO_NUMBER'a gönderir. Mesaj metni Telegram ile BİREBİR aynıdır:
telegram_pub.build_deal_message(..., fmt="wa").
"""
import logging
import os

import httpx

log = logging.getLogger("whatsapp_pub")

WA_PHONE_NUMBER_ID = os.getenv("WA_PHONE_NUMBER_ID", "")
WA_ACCESS_TOKEN = os.getenv("WA_ACCESS_TOKEN", "")
WA_TO_NUMBER = os.getenv("WA_TO_NUMBER", "")      # +905... biçimi


async def _post(client: httpx.AsyncClient, url: str, headers: dict, payload: dict) -> bool:
    r = await client.post(url, headers=headers, json=payload)
    if r.status_code == 200:
        return True
    log.warning(f"[wa] {r.status_code}: {r.text[:200]}")
    return False


async def _send_wa(to: str, text: str, image_url: str = None) -> bool:
    """Görsel varsa görsel + açıklama olarak, olmazsa (ya da başarısızsa) düz metin gönderir."""
    if not WA_PHONE_NUMBER_ID or not WA_ACCESS_TOKEN or not to:
        log.warning("[wa] WA ayarları eksik, mesaj atlandı")
        return False
    url = f"https://graph.facebook.com/v19.0/{WA_PHONE_NUMBER_ID}/messages"
    headers = {"Authorization": f"Bearer {WA_ACCESS_TOKEN}", "Content-Type": "application/json"}
    num = to.replace("+", "").replace(" ", "")
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            if image_url:
                ok = await _post(client, url, headers, {
                    "messaging_product": "whatsapp", "to": num, "type": "image",
                    "image": {"link": image_url, "caption": text}})
                if ok:
                    return True
                log.warning("[wa] görsel gönderilemedi, düz metin deneniyor")
            return await _post(client, url, headers, {
                "messaging_product": "whatsapp", "to": num, "type": "text", "text": {"body": text}})
    except Exception as e:
        log.warning(f"[wa] gönderim hatası: {e}")
        return False


async def publish_deal_whatsapp(deal_id: int, product: dict, new_price: float, old_price: float,
                                pct: float, short_slug: str):
    """Onaylanan fırsatı WhatsApp'a gönderir (Telegram ile aynı içerik)."""
    from telegram_pub import build_deal_message
    msg = build_deal_message(product, new_price, old_price, pct, short_slug, fmt="wa")
    await _send_wa(WA_TO_NUMBER, msg, product.get("image_url"))

"""Statik sayfalar, blog, sitemap, ayarlar, yorum API'leri."""
import os

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import RedirectResponse, Response

from comments import add_comment, delete_comment, get_product_comments, vote_comment
from db import get_db
from seo_content import (build_meta_tags, generate_sitemap_xml, get_article_by_slug,
                          list_articles)

from .deps import (_is_rate_limited, _verify_csrf, current_user, get_client_ip, now_str,
                   require_admin, templates)

router = APIRouter()


# ── Statik sayfalar ───────────────────────────────────────────

@router.get("/about")
async def about(request: Request):
    return templates.TemplateResponse("about.html", {"request": request, "user": current_user(request)})


@router.get("/faq")
async def faq(request: Request):
    return templates.TemplateResponse("faq.html", {"request": request, "user": current_user(request)})


@router.get("/privacy")
async def privacy(request: Request):
    return templates.TemplateResponse("privacy.html", {"request": request, "user": current_user(request)})


@router.get("/terms")
async def terms(request: Request):
    return templates.TemplateResponse("terms.html", {"request": request, "user": current_user(request)})


@router.get("/contact")
async def contact_get(request: Request):
    return templates.TemplateResponse("contact.html", {"request": request, "user": current_user(request)})


@router.post("/contact")
async def contact_post(request: Request, name: str = Form(""), email: str = Form(""),
                       subject: str = Form(""), message: str = Form(""), csrf_token: str = Form("")):
    ip = request.client.host if request.client else "unknown"
    if _is_rate_limited(ip, "contact"):
        return templates.TemplateResponse("contact.html", {"request": request,
                                                           "user": current_user(request),
                                                           "error": "Çok fazla istek. Lütfen bekleyin."})
    if not _verify_csrf(request, csrf_token):
        return templates.TemplateResponse("contact.html", {"request": request,
                                                           "user": current_user(request),
                                                           "error": "Geçersiz istek. Sayfayı yenileyip tekrar dene."})
    user = current_user(request)
    if not name or not email or not message:
        return templates.TemplateResponse("contact.html", {
            "request": request, "user": user, "error": "Tüm alanları doldurun."})
    from email_utils import send_email
    from html import escape as _he
    admin_email = os.getenv("ADMIN_EMAIL", os.getenv("SMTP_USER", ""))
    html_body = (f"<p><b>Ad:</b> {_he(name)}</p>"
                 f"<p><b>E-posta:</b> {_he(email)}</p>"
                 f"<p><b>Mesaj:</b><br>{_he(message)}</p>")
    send_email(admin_email, f"[FırsatVakti İletişim] {subject}", html_body)
    return templates.TemplateResponse("contact.html", {"request": request, "user": user, "sent": True})


# ── Yorum API'leri ────────────────────────────────────────────

@router.post("/api/comment")
async def api_add_comment(request: Request, product_id: int = Form(...),
                           body: str = Form(...), rating: int = Form(None),
                           parent_id: int = Form(None)):
    user = current_user(request)
    if not user:
        raise HTTPException(401, "Giriş yap")
    result = add_comment(get_db(), product_id, user["id"], body, rating, parent_id)
    if not result["ok"]:
        raise HTTPException(400, result["error"])
    return RedirectResponse(request.headers.get("referer", f"/product/{product_id}"), status_code=302)


@router.get("/api/comments/{product_id}")
async def api_get_comments(product_id: int, page: int = 1, sort: str = "newest"):
    return get_product_comments(get_db(), product_id, page=page, sort=sort)


@router.post("/api/comment/{comment_id}/vote")
async def api_vote(comment_id: int, request: Request, vote: int = Form(...)):
    user = current_user(request)
    if not user:
        raise HTTPException(401, "Giriş yap")
    result = vote_comment(get_db(), comment_id, user["id"], vote)
    if not result["ok"]:
        raise HTTPException(400, result["error"])
    return result


@router.post("/api/comment/{comment_id}/delete")
async def api_del_comment(comment_id: int, request: Request):
    user = current_user(request)
    if not user:
        raise HTTPException(401, "Giriş yap")
    result = delete_comment(get_db(), comment_id, user["id"], user["role"] == "admin")
    if not result["ok"]:
        raise HTTPException(400, result["error"])
    return RedirectResponse(request.headers.get("referer", "/"), status_code=302)


# ── Blog ──────────────────────────────────────────────────────

@router.get("/blog")
async def blog_list_page(request: Request, category: str = "", page: int = 1):
    data = list_articles(get_db(), category=category or None, page=page)
    return templates.TemplateResponse("blog_list.html", {
        "request": request, "user": current_user(request),
        "articles": data["articles"], "total_pages": data["total_pages"],
        "page": page, "category": category,
    })


@router.get("/blog/{slug}")
async def blog_detail_page(request: Request, slug: str):
    article = get_article_by_slug(get_db(), slug)
    if not article:
        raise HTTPException(404, "Yazı bulunamadı")
    meta = build_meta_tags("article", article)
    # Taslak (draft) makaleler /blog listesinde ve sitemap'te yok ama doğrudan
    # slug URL'siyle 200 dönüyor; şimdiye kadar robots meta'sı da "index, follow"
    # geliyordu — bir yerden linklenirse/keşfedilirse indexlenebiliyordu.
    # Yayınlanmamış makaleler ürün/karşılaştırma sayfalarındaki ince-içerik
    # noindex deseniyle aynı şekilde noindex edilir (2026-11-28 SEO raporu).
    if (article.get("status") or "") != "published":
        meta["robots"] = "noindex, follow"
    return templates.TemplateResponse("blog_detail.html", {
        "request": request, "user": current_user(request), "article": article, "meta": meta,
    })


# ── Sitemap & Robots ──────────────────────────────────────────

_sitemap_cache = {"xml": None, "ts": 0.0}


@router.get("/sitemap.xml")
async def sitemap():
    import asyncio, time
    # ~35k URL'lik sorgu — her bot isteğinde tekrar üretmemek için 30 dk cache
    if not _sitemap_cache["xml"] or time.time() - _sitemap_cache["ts"] > 1800:
        _sitemap_cache["xml"] = await asyncio.to_thread(lambda: generate_sitemap_xml(get_db()))
        _sitemap_cache["ts"] = time.time()
    return Response(content=_sitemap_cache["xml"], media_type="application/xml")


@router.get("/robots.txt")
async def robots():
    return Response(
        content=(
            "User-agent: *\n"
            "Allow: /\n"
            "Disallow: /admin\n"
            "Disallow: /api/\n"
            "Disallow: /go/\n"          # affiliate yönlendirmeleri — crawl bütçesi israfı
            "Disallow: /watch/\n"
            "Disallow: /unwatch/\n"
            "Disallow: /*?*sort=\n"     # sıralama varyantları — kopya içerik
            "Disallow: /*?*tab=\n"
            "\n"
            "Sitemap: https://firsatvakti.com/sitemap.xml\n"
        ),
        media_type="text/plain"
    )


@router.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return RedirectResponse("/static/img/favicon.svg", status_code=301)


# ── Ayarlar ───────────────────────────────────────────────────

def ensure_notify_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS notify_settings (
        id SERIAL PRIMARY KEY, user_id INTEGER UNIQUE REFERENCES users(id),
        tg_chat_id TEXT DEFAULT '', wa_phone TEXT DEFAULT '', min_discount INTEGER DEFAULT 10,
        platforms TEXT DEFAULT 'amazon,trendyol,n11', tg_active INTEGER DEFAULT 0,
        wa_active INTEGER DEFAULT 0, updated_at TEXT)""")
    db.commit()


@router.get("/settings")
async def settings_get(request: Request):
    user = current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=302)
    db = get_db()
    ensure_notify_table(db)
    tg = db.execute("SELECT * FROM tg_subscriptions WHERE user_id=?", (user["id"],)).fetchone()
    notify = db.execute("SELECT * FROM notify_settings WHERE user_id=?", (user["id"],)).fetchone()
    tracked = db.execute("""
        SELECT * FROM (
            SELECT DISTINCT ON (p.id)
                   p.*, ph.price_value as current_price,
                   d.discount_pct, d.new_price, d.old_price, d.active as deal_active,
                   sl.submitted_at
            FROM submit_log sl
            JOIN products p ON sl.product_id = p.id
            LEFT JOIN (SELECT product_id, MAX(price_value) as price_value FROM price_history GROUP BY product_id) ph ON ph.product_id = p.id
            LEFT JOIN (SELECT product_id, discount_pct, new_price, old_price, active FROM deals WHERE active=1 ORDER BY id DESC LIMIT 1) d ON d.product_id = p.id
            WHERE sl.user_id=? AND sl.product_id IS NOT NULL
            ORDER BY p.id, sl.submitted_at DESC
        ) sub
        ORDER BY submitted_at DESC LIMIT 30
    """, (user["id"],)).fetchall()
    watchlist_count = db.execute(
        "SELECT COUNT(*) FROM product_watchlist WHERE user_id=?", (user["id"],)
    ).fetchone()[0]
    return templates.TemplateResponse("settings.html", {
        "request": request, "user": user, "tg": tg,
        "notify": notify, "tracked": tracked, "watchlist_count": watchlist_count,
    })


@router.post("/settings/telegram")
async def settings_tg(request: Request, tg_chat_id: str = Form(""), wa_phone: str = Form(""),
                       min_discount: int = Form(10), tg_active: str = Form(""),
                       wa_active: str = Form(""), platforms: list = Form([])):
    user = current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=302)
    db = get_db()
    ensure_notify_table(db)
    plat_str = ",".join(platforms) if platforms else "amazon,trendyol,n11"
    tg_on, wa_on = 1 if tg_active else 0, 1 if wa_active else 0
    db.execute(
        "INSERT INTO notify_settings(user_id,tg_chat_id,wa_phone,min_discount,platforms,tg_active,wa_active,updated_at)"
        " VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET tg_chat_id=excluded.tg_chat_id,"
        "wa_phone=excluded.wa_phone,min_discount=excluded.min_discount,platforms=excluded.platforms,"
        "tg_active=excluded.tg_active,wa_active=excluded.wa_active,updated_at=excluded.updated_at",
        (user["id"], tg_chat_id.strip(), wa_phone.strip(), min_discount, plat_str, tg_on, wa_on, now_str())
    )
    if tg_on and tg_chat_id.strip():
        db.execute(
            "INSERT INTO tg_subscriptions(user_id,chat_id,min_discount_pct,platforms,active,updated_at)"
            " VALUES(?,?,?,?,1,?) ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id,"
            "min_discount_pct=excluded.min_discount_pct,platforms=excluded.platforms,active=1,updated_at=excluded.updated_at",
            (user["id"], tg_chat_id.strip(), min_discount, plat_str, now_str())
        )
    else:
        db.execute("UPDATE tg_subscriptions SET active=0 WHERE user_id=?", (user["id"],))
    db.commit()
    return RedirectResponse("/settings?saved=1", status_code=302)


# ── Yeni tema (2026-10-13): fırsat oyları ve fiyat alarmları ───────────────────

@router.post("/api/deal/{deal_id}/vote")
async def deal_vote(deal_id: int, request: Request, vote: int = Form(...), csrf_token: str = Form("")):
    """İyi (+1) / kötü (-1) fırsat oyu. Aynı oya tekrar basmak oyu geri alır.
    Misafirler IP özetiyle oy verebilir; oylar şimdilik gösterilmiyor."""
    import hashlib
    if not _verify_csrf(request, csrf_token):
        raise HTTPException(403, "Geçersiz istek")
    ip = get_client_ip(request)
    if _is_rate_limited(ip, "vote"):
        raise HTTPException(429, "Çok fazla oy, biraz bekle")
    if vote not in (1, -1):
        raise HTTPException(400, "Geçersiz oy")
    db = get_db()
    if not db.execute("SELECT 1 FROM deals WHERE id=?", (deal_id,)).fetchone():
        raise HTTPException(404, "Fırsat bulunamadı")
    user = current_user(request)
    voter = f"u:{user['id']}" if user else "ip:" + hashlib.sha256(ip.encode()).hexdigest()[:16]
    existing = db.execute("SELECT vote FROM deal_votes WHERE deal_id=? AND voter=?",
                          (deal_id, voter)).fetchone()
    if existing and existing["vote"] == vote:
        db.execute("DELETE FROM deal_votes WHERE deal_id=? AND voter=?", (deal_id, voter))
        state = 0
    else:
        db.execute(
            "INSERT INTO deal_votes(deal_id, voter, vote, created_at) VALUES(?,?,?,?) "
            "ON CONFLICT(deal_id, voter) DO UPDATE SET vote=excluded.vote, created_at=excluded.created_at",
            (deal_id, voter, vote, now_str()))
        state = vote
    db.commit()
    return {"ok": True, "vote": state}


@router.get("/alerts")
async def alerts_page(request: Request, ok: str = "", err: str = ""):
    from price_alerts import MAX_ALERTS_PER_USER, MIN_PCT_OPTIONS
    user = current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=302)
    rows = get_db().execute(
        "SELECT id, keyword, min_pct, created_at, last_notified_at FROM price_alerts "
        "WHERE user_id=? ORDER BY id DESC", (user["id"],)).fetchall()
    return templates.TemplateResponse("alerts.html", {
        "request": request, "user": user, "alerts": rows, "ok": ok, "err": err,
        "max_alerts": MAX_ALERTS_PER_USER, "pct_options": MIN_PCT_OPTIONS,
        "meta": {"title": "Fiyat Alarmlarım | FırsatVakti", "robots": "noindex, follow"},
    })


@router.post("/alerts")
async def alerts_create(request: Request, keyword: str = Form(""), min_pct: int = Form(10),
                        csrf_token: str = Form("")):
    from price_alerts import MAX_ALERTS_PER_USER, MIN_PCT_OPTIONS
    user = current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=302)
    if not _verify_csrf(request, csrf_token) or _is_rate_limited(get_client_ip(request), "alert"):
        return RedirectResponse("/alerts?err=istek", status_code=303)
    kw = " ".join(keyword.split())[:60]
    if len(kw) < 2:
        return RedirectResponse("/alerts?err=kelime", status_code=303)
    if min_pct not in MIN_PCT_OPTIONS:
        min_pct = MIN_PCT_OPTIONS[0]
    db = get_db()
    count = db.execute("SELECT COUNT(*) FROM price_alerts WHERE user_id=?", (user["id"],)).fetchone()[0]
    if count >= MAX_ALERTS_PER_USER:
        return RedirectResponse("/alerts?err=limit", status_code=303)
    db.execute("INSERT INTO price_alerts(user_id, keyword, min_pct, created_at) VALUES(?,?,?,?)",
               (user["id"], kw, min_pct, now_str()))
    db.commit()
    return RedirectResponse("/alerts?ok=1", status_code=303)


@router.post("/alerts/{alert_id}/delete")
async def alerts_delete(alert_id: int, request: Request, csrf_token: str = Form("")):
    user = current_user(request)
    if not user:
        return RedirectResponse("/login", status_code=302)
    if _verify_csrf(request, csrf_token):
        db = get_db()
        db.execute("DELETE FROM price_alerts WHERE id=? AND user_id=?", (alert_id, user["id"]))
        db.commit()
    return RedirectResponse("/alerts", status_code=303)

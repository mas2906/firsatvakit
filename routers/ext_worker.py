"""Chrome eklentisi Amazon işçisi: iş al (claim) / sonuç gönder (submit) / durum.

Eklenti Postgres'e bağlanmaz; yalnız bu uçlarla konuşur (X-Ext-Key, env EXT_API_KEY).
Eklenti ham sayfa HTML'ini (gzip) gönderir, ayrıştırma + fırsat kararı VPS'te yapılır:
scrapers/amazon_parse.analyze_html → mevcut scraper-webhook hattı (_save_scraped_data_async).
Böylece parser düzeltmesi eklentiyi yeniden dağıtmayı gerektirmez.

Amazon işçisi seçimi (settings.amazon_worker): scraper (varsayılan) | extension | both.
`scraper` iken eklenti iş alamaz; `extension` iken Ubuntu scraper'ı Amazon işi almaz
(api.pending_jobs).

Engel/yaş kapısı sayfaları AŞILMAYA ÇALIŞILMAZ: engel gelirse artan askı (15dk→6sa),
doğrulama sayfasına tıklama/çözme yok.
"""
import asyncio
import hmac
import logging
import os
import random
import time
import zlib

from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request
from fastapi.responses import JSONResponse

from db import get_db
from sync_status import paused_platforms

from .api import _save_scraped_data_async
from .deps import now_str, require_admin, require_csrf

log = logging.getLogger("main")

router = APIRouter()

EXT_KEY = os.getenv("EXT_API_KEY", "")
MODE_KEY = "amazon_worker"
INTERVAL_KEY = "amazon_ext_interval"      # "30-40" (sn); yoksa varsayılan
MODES = ("scraper", "extension", "both")
DEFAULT_INTERVAL = (8, 12)                # eklenti 30 sn altını döngüyle bekler (~360 sayfa/sa)
MIN_INTERVAL = 1
HOLD_STEPS = (900, 1800, 3600, 7200, 14400, 21600)   # engel askısı: 15dk→6sa (scraper devre kesicisiyle aynı)
MAX_HTML_BYTES = 12 * 1024 * 1024
AMAZON_HOST = "www.amazon.com.tr"

_EXT: dict = {
    "last_seen": 0.0, "hold_until": 0.0, "streak": 0, "version": "",
    "counts": {}, "last_outcome": "", "last_outcome_at": 0.0, "last_product": 0,
}


def _auth(request: Request) -> None:
    key = request.headers.get("X-Ext-Key", "")
    if not EXT_KEY:
        raise HTTPException(401, "EXT_API_KEY tanımlı değil")
    if not hmac.compare_digest(key.encode(), EXT_KEY.encode()):
        raise HTTPException(401, "Geçersiz anahtar")


def amazon_worker_mode(db) -> str:
    row = db.execute("SELECT value FROM settings WHERE key=?", (MODE_KEY,)).fetchone()
    mode = (row["value"] if row else "") or "scraper"
    return mode if mode in MODES else "scraper"


def _interval(db) -> tuple:
    row = db.execute("SELECT value FROM settings WHERE key=?", (INTERVAL_KEY,)).fetchone()
    try:
        lo, hi = (int(x) for x in str(row["value"]).split("-"))
        lo = max(MIN_INTERVAL, lo)
        return lo, max(lo, hi)
    except Exception:
        return DEFAULT_INTERVAL


def _next_wait(db) -> int:
    lo, hi = _interval(db)
    return random.randint(lo, hi)


@router.get("/api/ext/claim")
async def ext_claim(request: Request, limit: int = 1):
    """Eklenti iş ister. Dönüş: {jobs:[...], wait_s, reason}. İş yoksa wait_s kadar sonra tekrar sorar."""
    _auth(request)
    now = time.time()
    _EXT["last_seen"] = now
    _EXT["version"] = request.headers.get("X-Ext-Version", "")[:20]
    db = get_db()
    mode = amazon_worker_mode(db)
    if mode == "scraper":
        return {"jobs": [], "wait_s": 300, "reason": "mod_scraper"}
    if "amazon" in paused_platforms(db):
        return {"jobs": [], "wait_s": 60, "reason": "durduruldu"}
    if _EXT["hold_until"] > now:
        return {"jobs": [], "wait_s": int(_EXT["hold_until"] - now) + 1, "reason": "engel_askisi"}
    limit = max(1, min(int(limit), 3))
    rows = db.execute(
        """SELECT sq.id AS sq_id, sq.product_id, sq.priority, p.source_url, p.image_url AS cached_image,
                  (CASE WHEN p.title IS NOT NULL AND LENGTH(TRIM(p.title))>3 AND p.image_url IS NOT NULL
                        AND LENGTH(p.image_url)>10 THEN 1 ELSE 0 END) AS has_metadata
           FROM scan_queue sq JOIN products p ON p.id = sq.product_id
           WHERE sq.status='pending' AND p.platform='amazon'
           ORDER BY sq.priority ASC, CASE WHEN sq.priority < 0 THEN sq.created_at END DESC NULLS LAST, sq.created_at ASC
           LIMIT ?""", (limit * 3,)
    ).fetchall()
    jobs = []
    for r in rows:
        if len(jobs) >= limit:
            break
        url = r["source_url"] or ""
        if not url.startswith(f"https://{AMAZON_HOST}/"):
            continue
        # Atomik sahiplenme: Ubuntu scraper'ı da (both modu) aynı kuyruktan alabilir
        cur = db.execute(
            "UPDATE scan_queue SET status='processing', updated_at=? WHERE id=? AND status='pending'",
            (now_str(), r["sq_id"]))
        if cur.rowcount != 1:
            continue
        # Görseli kayıtlı olmayan ürünlerde eklenti görselleri de yükler; kayıtlılarda engeller (hız)
        has_img = bool(r["cached_image"] and len(str(r["cached_image"])) > 10)
        jobs.append({"product_id": r["product_id"], "url": url, "priority": r["priority"],
                     "needs_image": not has_img})
    if jobs:
        db.commit()
    return {"jobs": jobs, "wait_s": 0 if jobs else 3, "reason": "" if jobs else "kuyruk_bos"}


@router.post("/api/ext/submit")
async def ext_submit(request: Request, background_tasks: BackgroundTasks,
                     product_id: int, final_url: str = "", client_error: str = ""):
    """Gövde: gzip'lenmiş sayfa HTML'i (client_error doluysa boş olabilir)."""
    _auth(request)
    now = time.time()
    _EXT["last_seen"] = now
    db = get_db()
    prod = db.execute(
        "SELECT id, platform, source_url, image_url, title FROM products WHERE id=?", (product_id,)
    ).fetchone()
    if not prod or prod["platform"] != "amazon":
        raise HTTPException(404, "Amazon ürünü değil")
    url = prod["source_url"] or ""
    q = db.execute("SELECT priority FROM scan_queue WHERE product_id=?", (product_id,)).fetchone()
    has_meta = bool(prod["title"] and len(prod["title"].strip()) > 3
                    and prod["image_url"] and len(prod["image_url"]) > 10)
    price_only = bool((q and q["priority"] == 1) or has_meta)

    body = await request.body()
    if client_error:
        outcome, data = "client_error", {"error": client_error[:80]}
    else:
        try:
            d = zlib.decompressobj(31)          # gzip
            raw = d.decompress(body, MAX_HTML_BYTES)
            html = raw.decode("utf-8", errors="replace")
        except Exception:
            raise HTTPException(400, "Geçersiz gzip gövde")
        from scrapers.amazon_parse import analyze_html
        outcome, data = await asyncio.to_thread(
            analyze_html, html, url, final_url, price_only, prod["image_url"] or None)

    if outcome == "blocked":
        _EXT["streak"] += 1
        step = HOLD_STEPS[min(_EXT["streak"] - 1, len(HOLD_STEPS) - 1)]
        _EXT["hold_until"] = now + step
        wait_s = step
        log.warning(f"[ext] 🚫 engel #{product_id} (ardışık {_EXT['streak']}) — askı {step // 60} dk")
    else:
        if outcome in ("ok", "stock_out"):
            _EXT["streak"] = 0
            _EXT["hold_until"] = 0.0
        wait_s = _next_wait(db)

    c = _EXT["counts"]
    c[outcome] = c.get(outcome, 0) + 1
    _EXT.update(last_outcome=outcome, last_outcome_at=now, last_product=product_id)
    log.info(f"[ext] #{product_id} {outcome}"
             + (f" fiyat={data.get('price')} stok={data.get('stock')}" if outcome == "ok" else ""))
    background_tasks.add_task(_save_scraped_data_async, product_id, data, url, "amazon")
    return {"ok": True, "outcome": outcome, "wait_s": wait_s}


def ext_snapshot(db) -> dict:
    now = time.time()
    return {
        "mode": amazon_worker_mode(db),
        "interval": list(_interval(db)),
        "ext_online": now - _EXT["last_seen"] < 180 if _EXT["last_seen"] else False,
        "last_seen_s_ago": int(now - _EXT["last_seen"]) if _EXT["last_seen"] else None,
        "version": _EXT["version"],
        "hold_left_s": max(0, int(_EXT["hold_until"] - now)),
        "blocked_streak": _EXT["streak"],
        "counts_since_restart": _EXT["counts"],
        "last_outcome": _EXT["last_outcome"],
        "last_outcome_s_ago": int(now - _EXT["last_outcome_at"]) if _EXT["last_outcome_at"] else None,
    }


@router.get("/api/ext/status")
async def ext_status(request: Request):
    require_admin(request)
    return JSONResponse(ext_snapshot(get_db()))


@router.post("/admin/amazon-worker", dependencies=[Depends(require_csrf)])
async def set_amazon_worker(request: Request, mode: str = Form(...), interval: str = Form("")):
    """mode: scraper | extension | both. interval (isteğe bağlı): "30-40" sn."""
    require_admin(request)
    if mode not in MODES:
        raise HTTPException(400, "Geçersiz mod")
    db = get_db()
    ts = now_str()
    upsert = ("INSERT INTO settings(key,value,updated_at) VALUES(?,?,?) "
              "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at")
    db.execute(upsert, (MODE_KEY, mode, ts))
    if interval:
        try:
            lo, hi = (int(x) for x in interval.split("-"))
            assert MIN_INTERVAL <= lo <= hi <= 3600
        except Exception:
            raise HTTPException(400, f"interval 'min-max' sn, en az {MIN_INTERVAL}")
        db.execute(upsert, (INTERVAL_KEY, f"{lo}-{hi}", ts))
    db.commit()
    log.info(f"[ext] Amazon işçisi: {mode}")
    return JSONResponse({"mode": mode, "interval": list(_interval(db))})

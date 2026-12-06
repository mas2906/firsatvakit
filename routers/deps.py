"""Paylaşılan yardımcı fonksiyonlar ve durum — tüm router'lar buradan import eder."""
import os
import secrets
import time
from datetime import datetime
from typing import Optional

from fastapi import HTTPException, Request
from fastapi.templating import Jinja2Templates

from config import INDEX_CACHE_TTL_SECS, RATE_LIMIT_MAX_REQUESTS, RATE_LIMIT_WINDOW_SECS
from db import get_db

templates = Jinja2Templates(directory="templates")


def _time_ago(value):
    if not value:
        return ""
    try:
        dt = datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        diff = int((datetime.utcnow() - dt).total_seconds())
        if diff < 60:
            return "az önce kontrol edildi"
        if diff < 3600:
            return f"{diff//60} dk önce kontrol edildi"
        if diff < 86400:
            return f"{diff//3600} sa önce kontrol edildi"
        return f"{diff//86400} gün önce kontrol edildi"
    except Exception:
        return ""


def _hours_since(value):
    if not value:
        return 9999
    try:
        dt = datetime.strptime(str(value), "%Y-%m-%d %H:%M:%S")
        return int((datetime.utcnow() - dt).total_seconds() / 3600)
    except Exception:
        return 9999


def _price_tr(value):
    """3798.9 → '3.798,90'  (Türk fiyat formatı)"""
    try:
        v = float(value)
        formatted = f"{v:,.2f}"
        return formatted.replace(",", "X").replace(".", ",").replace("X", ".")
    except (TypeError, ValueError):
        return value


def _tr_time(value, date_only: bool = False):
    """Veritabanındaki UTC zaman damgasını Türkiye saatine (UTC+3, yaz saati yok) çevirip gösterir.
    Saklama UTC kalır; yalnız ekranda +3 saat eklenir. Çözülemezse değeri olduğu gibi döndürür."""
    if not value:
        return ""
    try:
        from datetime import timedelta
        dt = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S") + timedelta(hours=3)
        return dt.strftime("%Y-%m-%d" if date_only else "%Y-%m-%d %H:%M")
    except Exception:
        return str(value)[:16]


templates.env.filters["tr_time"] = _tr_time
templates.env.filters["time_ago"] = _time_ago
templates.env.filters["hours_since"] = _hours_since
templates.env.filters["price_tr"] = _price_tr


def _product_code(v):
    """Ürün kodu gösterimi: Hepsiburada '...-pm-HBC000…' linklerinden gelen 'pm-' öneki (satıcı-ürün
    işareti, kodun parçası değil) gösterilmez. Veritabanındaki değer değişmez (eşleşme bozulmasın)."""
    s = str(v or "")
    return s[3:] if s[:3].lower() == "pm-" else s


templates.env.filters["product_code"] = _product_code


def _price_short(value):
    """Kart fiyatı: 1599.0 → '1.599', 2549.15 → '2.549,15' (kuruş sadece varsa)."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return value
    if abs(v - round(v)) < 0.005:
        return f"{int(round(v)):,}".replace(",", ".")
    return _price_tr(v)


def _ago(value):
    """'2026-10-13 10:00:00' → '2 sa önce' (kartlardaki eklenme zamanı)."""
    if not value:
        return ""
    try:
        dt = datetime.strptime(str(value)[:19], "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return ""
    s = int((datetime.utcnow() - dt).total_seconds())
    if s < 60:
        return "az önce"
    if s < 3600:
        return f"{s // 60} dk önce"
    if s < 86400:
        return f"{s // 3600} sa önce"
    return f"{s // 86400} gün önce"


templates.env.filters["price_s"] = _price_short
templates.env.filters["ago"] = _ago

# ── Rate limiting (in-memory, IP bazlı) ──────────────────────
_rate_store: dict = {}
_RATE_CLEANUP_INTERVAL = 300
_rate_last_cleanup = 0.0


def _is_rate_limited(ip: str, action: str) -> bool:
    global _rate_last_cleanup
    limit = RATE_LIMIT_MAX_REQUESTS.get(action, 10)
    window = RATE_LIMIT_WINDOW_SECS
    now = time.time()
    key = f"{ip}:{action}"
    _rate_store.setdefault(key, [])
    _rate_store[key] = [t for t in _rate_store[key] if now - t < window]
    if len(_rate_store[key]) >= limit:
        return True
    _rate_store[key].append(now)
    if not _rate_store[key]:
        del _rate_store[key]
        return False
    if now - _rate_last_cleanup > _RATE_CLEANUP_INTERVAL:
        _rate_last_cleanup = now
        stale = [k for k, ts in _rate_store.items() if not any(now - t < window for t in ts)]
        for k in stale:
            del _rate_store[k]
    return False


# ── CSRF doğrulama ────────────────────────────────────────────
def _verify_csrf(request: Request, csrf_token: str) -> bool:
    cookie = request.cookies.get("csrftoken", "")
    if not cookie or not csrf_token:
        return False
    return secrets.compare_digest(cookie, csrf_token)


async def require_csrf(request: Request) -> None:
    """
    Admin router'ındaki tüm POST/PUT/PATCH/DELETE isteklerine uygulanan CSRF guard.
    İki yol kabul edilir (öncelik sırasıyla):
      1. X-CSRFToken başlığı — JavaScript/fetch tabanlı istekler için
      2. Origin/Referer başlığı — token yoksa güvenilir kaynak kontrolü
    """
    if request.method not in ("POST", "PUT", "PATCH", "DELETE"):
        return
    header_token = request.headers.get("X-CSRFToken", "")
    if header_token:
        if not _verify_csrf(request, header_token):
            raise HTTPException(403, "Geçersiz CSRF token")
        return
    # Header yoksa Origin/Referer ile kaynak doğrula.
    # DİKKAT: tam eşleşme (==) şart — startswith() ile "https://site.com.evil.com"
    # gibi bir Origin de geçerli sayılırdı (CSRF korumasını tamamen atlatırdı).
    site = os.getenv("SITE_URL", "https://firsatvakti.com").rstrip("/")
    origin  = request.headers.get("Origin", "").rstrip("/")
    referer = request.headers.get("Referer", "")
    referer_origin = referer.split("/", 3)
    referer_origin = "/".join(referer_origin[:3]) if len(referer_origin) >= 3 else referer
    if origin and origin != site:
        raise HTTPException(403, "Geçersiz istek kaynağı (CSRF)")
    if not origin and referer_origin != site:
        raise HTTPException(403, "Geçersiz istek kaynağı (CSRF)")


# ── Ana sayfa cache (TTL bazlı) ───────────────────────────────
_index_cache: dict = {}


def _cache_get(key: str):
    entry = _index_cache.get(key)
    if entry and (time.time() - entry["ts"]) < INDEX_CACHE_TTL_SECS:
        return entry["data"]
    return None


def _cache_set(key: str, data):
    _index_cache[key] = {"data": data, "ts": time.time()}


def cache_invalidate_index():
    """Deal onaylandığında veya reddedildiğinde tüm index cache'ini temizle."""
    keys = [k for k in _index_cache if k.startswith("index_")]
    for k in keys:
        del _index_cache[k]


# ── Sorgu yardımcıları ────────────────────────────────────────
_GROUP_CHEAPEST_FILTER = (
    " AND NOT EXISTS ("
    "SELECT 1 FROM product_group_members pgm_m"
    " JOIN product_group_members pgm_o ON pgm_o.group_id=pgm_m.group_id AND pgm_o.product_id!=d.product_id"
    " JOIN (SELECT product_id,MAX(id) as max_id FROM deals where active=1 GROUP BY product_id) bo ON bo.product_id=pgm_o.product_id"
    " JOIN deals d_o ON d_o.id=bo.max_id"
    " where pgm_m.product_id=d.product_id AND d_o.new_price<d.new_price)"
)


def get_ticker_items(db):
    return db.execute("""
        SELECT d.discount_pct, d.new_price, p.title, p.platform
        FROM deals d JOIN products p ON d.product_id = p.id
        INNER JOIN (SELECT product_id, MAX(id) as max_id FROM deals WHERE active=1 GROUP BY product_id) best ON d.id = best.max_id
        ORDER BY d.created_at DESC LIMIT 10
    """).fetchall()


def now_str() -> str:
    from datetime import timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def current_user(request: Request) -> Optional[dict]:
    uid = request.session.get("user_id") if hasattr(request, "session") else None
    if not uid:
        return None
    return get_db().execute(
        "SELECT id, username, email, role FROM users WHERE id=?", (uid,)
    ).fetchone()


def get_client_ip(request: Request) -> str:
    """Gerçek istemci IP'si. Uygulama sadece 127.0.0.1'de dinliyor (nginx
    dışından erişilemez) ve nginx X-Real-IP'yi $remote_addr ile SABİT olarak
    set ediyor (proxy_set_header X-Real-IP $remote_addr) — yani istemci bu
    header'ı spoof edemez, nginx her zaman üzerine yazar. Bu header
    okunmadan request.client.host kullanılırsa herkes nginx'in kendi IP'sini
    paylaşır ve rate-limit/brute-force kilidi fiilen anlamsızlaşır.

    Site Cloudflare arkasında: nginx'in $remote_addr'ı (dolayısıyla X-Real-IP)
    Cloudflare edge IP'si — aynı bölgedeki TÜM mobil kullanıcılar aynı birkaç
    edge IP'sini paylaşıyor ve misafir link limiti (günde 3) başkaları
    tarafından tüketiliyordu. Gerçek istemci IP'si CF-Connecting-IP'de."""
    cf_ip = request.headers.get("CF-Connecting-IP", "").strip()
    if cf_ip:
        return cf_ip
    real_ip = request.headers.get("X-Real-IP", "").strip()
    if real_ip:
        return real_ip
    return request.client.host if request.client else "unknown"


def require_admin(request: Request):
    user = current_user(request)
    if not user or user["role"] != "admin":
        raise HTTPException(403, "Erişim yok")
    return user


# Roller (2026-11-13): user, editor, admin. Editör paneli açar ve bekleyen fırsatları
# tek tek onaylar/reddeder; geri kalan her şey (silme, toplu red, scraper, kullanıcılar) admin.
ROLES = ("user", "editor", "admin")
STAFF_ROLES = ("admin", "editor")


def require_staff(request: Request):
    """Admin veya editör — yalnız fırsat onayı/reddi ve panel görüntüleme için."""
    user = current_user(request)
    if not user or user["role"] not in STAFF_ROLES:
        raise HTTPException(403, "Erişim yok")
    return user

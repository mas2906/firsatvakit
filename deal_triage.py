"""Fırsat triajı (2026-12-04): bekleyen fırsatların hepsine tek tek bakmak yerine
  auto    → kuralları net karşılayan fırsat otomatik onaylanıp yayınlanır
  suspect → şüpheli (çok yüksek indirim, kısa geçmiş, zam sonrası indirim): kimseye bildirim gitmez
  review  → insan kararı: tek tek mesaj yerine günde 2 kez "en iyi 10 aday" özetinde gelir

Sonuç deals.admin_note alanına `Triaj|<tür>|<puan>|<neden>` olarak yazılır (şema değişikliği yok);
admin paneli bekleyenleri bu puana göre sıralar. Kapatmak için TRIAGE_AUTO_APPROVE=0.
"""
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timedelta

from price_rules import deal_score

log = logging.getLogger("triage")

AUTO_ON = os.getenv("TRIAGE_AUTO_APPROVE", "1") != "0"
AUTO_PLATFORMS = ("amazon", "trendyol", "hepsiburada", "n11")
AUTO_MIN_PCT, AUTO_MAX_PCT = 20, 60       # bunun dışı otomatik onaylanmaz
AUTO_MIN_SCORE = 70                       # price_rules.deal_score (0-100)
AUTO_MIN_SPAN_DAYS = 30                   # fiyat geçmişi en az bu kadar eski
AUTO_QUALITY_SPAN_DAYS = 60               # yorum yoksa geçmiş en az bu kadar uzun olmalı
AUTO_MIN_REVIEWS, AUTO_MIN_RATING = 20, 4.0
AUTO_DAILY_CAP = int(os.getenv("TRIAGE_DAILY_CAP", "40"))   # günde en fazla bu kadar otomatik onay
SUSPECT_PCT, SUSPECT_SPAN_DAYS = 60, 7
NOTE_PREFIX = "Triaj|"
DIGEST_HOURS_TR = (10, 19)
DIGEST_SIZE = 10


@dataclass
class Triage:
    kind: str       # auto | review | suspect
    score: int
    reason: str

    def note(self) -> str:
        return f"{NOTE_PREFIX}{self.kind}|{self.score}|{self.reason.replace('|', '/')}"


def parse_note(note) -> tuple:
    """admin_note → (tür, puan, neden) ya da None."""
    s = str(note or "")
    if not s.startswith(NOTE_PREFIX):
        return None
    parts = s.split("|", 3)
    try:
        return parts[1], int(parts[2]), parts[3] if len(parts) > 3 else ""
    except (IndexError, ValueError):
        return None


def _span_days(points, now: datetime) -> int:
    ts = []
    for t, _ in points:
        try:
            ts.append(datetime.strptime(str(t)[:19], "%Y-%m-%d %H:%M:%S"))
        except ValueError:
            pass
    return (now - min(ts)).days if ts else 0


def classify(points, price: float, now: datetime, pct: float, product: dict,
             other_active: bool = False, auto_today: int = 0) -> Triage:
    """Saf fonksiyon: veritabanına dokunmaz (test edilebilir)."""
    sc = deal_score(points, price, now)
    span = _span_days(points, now)
    rc = int(product.get("review_count") or 0)
    rating = float(product.get("rating") or 0)
    title = (product.get("title") or "")
    stock_ok = (product.get("stock") or "") == "Stokta Var"

    # ── Şüpheli: bildirim yok, özet listesinde de en altta ──────────────────
    if pct > SUSPECT_PCT:
        return Triage("suspect", sc.score, f"%{pct:.0f} indirim çok yüksek, fiyatı kaynaktan doğrula")
    if span < SUSPECT_SPAN_DAYS:
        return Triage("suspect", sc.score, f"fiyat geçmişi yalnız {span} gün")
    if sc.pumped:
        return Triage("suspect", sc.score, "indirimden önce zamlanmış olabilir")

    # ── Otomatik onay: hepsi sağlanmalı ─────────────────────────────────────
    why_not = []
    if not AUTO_ON:
        why_not.append("otomatik onay kapalı")
    if product.get("platform") not in AUTO_PLATFORMS:
        why_not.append("platform otomatik onay dışı")
    if not stock_ok:
        why_not.append("stok doğrulanmadı")
    if not (AUTO_MIN_PCT <= pct <= AUTO_MAX_PCT):
        why_not.append(f"indirim %{pct:.0f} (otomatik aralık %{AUTO_MIN_PCT}-{AUTO_MAX_PCT})")
    if span < AUTO_MIN_SPAN_DAYS:
        why_not.append(f"geçmiş {span} gün (<{AUTO_MIN_SPAN_DAYS})")
    if sc.score < AUTO_MIN_SCORE:
        why_not.append(f"puan {sc.score} (<{AUTO_MIN_SCORE})")
    if sc.repeated:
        why_not.append("bu fiyat son 30 günde tekrarlanmış")
    if not (sc.all_time_low or sc.low30):
        why_not.append("30 günün dibinde değil")
    well_reviewed = rc >= AUTO_MIN_REVIEWS and rating >= AUTO_MIN_RATING
    if not (well_reviewed or span >= AUTO_QUALITY_SPAN_DAYS):
        why_not.append("yorum/geçmiş güveni yetersiz")
    if title.rstrip().endswith("(beden)"):
        why_not.append("beden varyantı")
    if other_active:
        why_not.append("başka mağazada aktif fırsat var")
    if auto_today >= AUTO_DAILY_CAP:
        why_not.append(f"günlük otomatik onay sınırı ({AUTO_DAILY_CAP}) doldu")

    bits = [f"{span} gün geçmiş", "tüm zamanların dibi" if sc.all_time_low else "30 günün dibi"]
    if well_reviewed:
        bits.append(f"{rc} yorum {rating:.1f}")
    if not why_not:
        return Triage("auto", sc.score, "; ".join(bits))
    return Triage("review", sc.score, "; ".join(bits) + " — elle bak: " + ", ".join(why_not[:2]))


def classify_deal(db, deal_id: int, product_id: int, price: float, pct: float, now_str: str) -> Triage:
    """Veritabanından gerekli bilgiyi toplayıp classify eder, sonucu admin_note'a yazar."""
    from routers.api import _price_points, _to_dt        # döngüsel içe aktarmayı önlemek için geç
    product = dict(db.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone())
    now = _to_dt(now_str)
    points = _price_points(db, product_id, 75)
    other = db.execute(
        "SELECT 1 FROM product_group_members g1 "
        "JOIN product_group_members g2 ON g1.group_id=g2.group_id AND g2.product_id<>g1.product_id "
        "JOIN deals d ON d.product_id=g2.product_id AND d.active=1 AND d.status='approved' "
        "WHERE g1.product_id=? LIMIT 1", (product_id,)).fetchone() is not None
    today = (now - timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
    auto_today = db.execute(
        "SELECT COUNT(*) FROM deals WHERE admin_note LIKE 'Triaj|auto|%' AND created_at>=?",
        (today,)).fetchone()[0]
    t = classify(points, price, now, pct, product, other, auto_today)
    db.execute("UPDATE deals SET admin_note=? WHERE id=? AND (admin_note IS NULL OR admin_note LIKE 'Triaj|%')",
               (t.note(), deal_id))
    db.commit()
    return t


async def auto_approve(db, deal_id: int) -> bool:
    """routers.admin.admin_approve_deal ile aynı yayın zinciri (Telegram kanalı + WhatsApp), onaylayan: sistem."""
    from routers.deps import cache_invalidate_index
    from telegram_pub import publish_deal
    from whatsapp_pub import publish_deal_whatsapp
    deal = db.execute("SELECT * FROM deals WHERE id=? AND status='pending'", (deal_id,)).fetchone()
    if not deal:
        return False
    db.execute("UPDATE deals SET active=1, status='approved' WHERE id=? AND status='pending'", (deal_id,))
    db.commit()
    slug_row = db.execute("SELECT slug FROM short_links WHERE deal_id=?", (deal_id,)).fetchone()
    slug = slug_row["slug"] if slug_row else ""
    prod = dict(db.execute("SELECT * FROM products WHERE id=?", (deal["product_id"],)).fetchone())
    prod["deal_id"] = deal_id
    prod["cart_discount"] = bool(deal["cart_discount"])
    await publish_deal(db, deal_id, prod, deal["new_price"], deal["old_price"], deal["discount_pct"], slug)
    try:
        await publish_deal_whatsapp(deal_id, prod, deal["new_price"], deal["old_price"],
                                    deal["discount_pct"], slug)
    except Exception as e:
        log.warning(f"[triaj] WhatsApp yayını başarısız (deal #{deal_id}): {e}")
    cache_invalidate_index()
    log.info(f"[triaj] ✅ Deal #{deal_id} otomatik onaylandı ve yayınlandı")
    return True


# ── Günlük özet (Telegram, admin sohbeti) ─────────────────────────────────────
def _tr(dt: datetime) -> datetime:
    return dt + timedelta(hours=3)


def _digest_text(db, since: str) -> str:
    from html import escape
    pend = db.execute(
        "SELECT d.id, d.old_price, d.new_price, d.discount_pct, d.admin_note, p.title, p.platform "
        "FROM deals d JOIN products p ON p.id=d.product_id "
        "WHERE d.status='pending' AND p.platform IN ('amazon','trendyol','hepsiburada','n11') "
        "AND (p.platform<>'amazon' OR p.stock<>'Stok Yok')").fetchall()
    review, suspect = [], 0
    for r in pend:
        n = parse_note(r["admin_note"])
        if n is None:
            continue                              # triajsız eski kayıt
        if n[0] == "suspect":
            suspect += 1
        elif n[0] == "review":
            review.append((n[1], n[2], r))
    review.sort(key=lambda x: -x[0])
    auto = db.execute(
        "SELECT d.id, d.new_price, d.discount_pct, p.title, p.platform FROM deals d "
        "JOIN products p ON p.id=d.product_id WHERE d.admin_note LIKE 'Triaj|auto|%' AND d.status='approved' "
        "AND d.created_at>=? "
        "ORDER BY d.id DESC", (since,)).fetchall()
    dom = os.getenv("SITE_URL", "https://firsatvakti.com")
    lines = ["📋 <b>Fırsat Özeti</b>", ""]
    lines.append(f"✅ Otomatik onaylanıp yayınlanan: <b>{len(auto)}</b>")
    for a in auto[:5]:
        lines.append(f" • <a href='{dom}/deal/{a['id']}'>{escape((a['title'] or '')[:45])}</a> "
                     f"%{a['discount_pct']:.0f} · {a['platform']}")
    if len(auto) > 5:
        lines.append(f" … ve {len(auto) - 5} tane daha (panelde 'Triaj otomatik')")
    lines += ["", f"👀 Senin bakacakların: <b>{len(review)}</b> — en iyi {min(DIGEST_SIZE, len(review))}:"]
    for sc, reason, r in review[:DIGEST_SIZE]:
        lines.append(f" {sc:>2} · {r['platform']} · {escape((r['title'] or '')[:45])}\n"
                     f"    {r['old_price']:.0f}→<b>{r['new_price']:.0f} TL</b> (%{r['discount_pct']:.0f}) — {escape(reason)}")
    lines += ["", f"⚠️ Şüpheli (bildirimsiz, panelde en altta): {suspect}",
              f"<a href='{dom}/admin'>Admin Paneli ↗</a>"]
    return "\n".join(lines)


async def send_digest(db, since: str) -> bool:
    from telegram_pub import ADMIN_CHAT_ID, ADMIN_TOKEN, _send
    if not ADMIN_TOKEN or not ADMIN_CHAT_ID:
        return False
    return bool(await _send(ADMIN_TOKEN, ADMIN_CHAT_ID, _digest_text(db, since)))

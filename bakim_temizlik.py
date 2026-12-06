#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Ürün temizliği (2026-12-06) — silmeyi sunucu değil bu betik yapar; günde bir firsatvakti-bakim
skill'i çağırır. Eski sunucu kurallarının aynısı + koruma listesi:

  stok_yok    stock='Stok Yok' ve oos_count >= OOS_DELETE_AFTER[platform] (varsayılan 1;
              Amazon'da fiyat geçmişi olmayan ürün 2). 24 saatlik sayım aralığını sunucu zaten uygular.
  olu_link    scraper_errors'ta son 14 günde en az 2 'dead_url' kaydı
  kaldirildi  son 14 günde en az 2 'kaldirildi' kaydı
  cok_hata    toplam hata kaydı >= 100
  ayni_barkod aynı mağazada aynı barkodlu kopyalar (en iyisi kalır, routers.api._barcode_rank)

Koruma (stok_yok/olu_link/kaldirildi/cok_hata için): takip listesi, makale, yorum. Beymen/Karaca asla.

Kullanım (VPS, /root/firsatvakti):
  venv/bin/python3 bakim_temizlik.py            # yalnız ölçer, hiçbir şey silmez (JSON çıktı)
  venv/bin/python3 bakim_temizlik.py --uygula   # siler
Ortam değişkenlerini systemd servisinden al (bkz. skill); .env'yi `source` etme.
"""
import json
import re
import sys

sys.path.insert(0, "/root/firsatvakti")

from db import get_db  # noqa: E402

LIMITS = {"stok_yok": 4000, "olu_link": 500, "kaldirildi": 500, "cok_hata": 500, "ayni_barkod": 500}
SKIP_PLATFORMS = ("beymen", "karaca")
CONFIRM_DAYS = 14


def _protected(db, ids: list) -> set:
    """Takip listesi, makale ya da yorumda geçen ürünler."""
    out = set()
    if not ids:
        return out
    for tbl in ("product_watchlist", "article_products", "comments"):
        for i in range(0, len(ids), 5000):
            chunk = ids[i:i + 5000]
            ph = ",".join("?" * len(chunk))
            out |= {r["product_id"] for r in db.execute(
                f"SELECT DISTINCT product_id FROM {tbl} WHERE product_id IN ({ph})", chunk).fetchall()}
    return out


def _candidates(db) -> dict:
    from routers.api import OOS_DELETE_AFTER, _barcode_rank
    skip = ",".join(f"'{p}'" for p in SKIP_PLATFORMS)
    c = {}

    # stok yok
    rows = db.execute(
        f"SELECT p.id, p.platform, p.oos_count, "
        f"(SELECT COUNT(*) FROM price_history ph WHERE ph.product_id=p.id) AS nph "
        f"FROM products p WHERE p.stock='Stok Yok' AND p.oos_count > 0 AND p.platform NOT IN ({skip})").fetchall()
    ids = []
    for r in rows:
        limit = OOS_DELETE_AFTER.get(r["platform"], 1)
        if r["platform"] == "amazon" and not r["nph"]:
            limit = min(limit, 2)
        if (r["oos_count"] or 0) >= limit:
            ids.append(r["id"])
    c["stok_yok"] = ids

    # ölü link / kaldırıldı / çok hata (scraper_errors'a bakar)
    c["olu_link"] = [r["product_id"] for r in db.execute(
        f"SELECT e.product_id FROM scraper_errors e JOIN products p ON p.id=e.product_id "
        f"WHERE e.error_msg LIKE 'dead_url%' AND e.occurred_at::timestamp > now() - interval '{CONFIRM_DAYS} days' "
        f"AND p.platform NOT IN ({skip}) GROUP BY e.product_id HAVING COUNT(*) >= 2").fetchall()]
    c["kaldirildi"] = [r["product_id"] for r in db.execute(
        f"SELECT e.product_id FROM scraper_errors e JOIN products p ON p.id=e.product_id "
        f"WHERE e.error_msg LIKE 'kaldirildi%' AND e.occurred_at::timestamp > now() - interval '{CONFIRM_DAYS} days' "
        f"AND p.platform NOT IN ({skip}) GROUP BY e.product_id HAVING COUNT(*) >= 2").fetchall()]
    c["cok_hata"] = [r["product_id"] for r in db.execute(
        f"SELECT e.product_id FROM scraper_errors e JOIN products p ON p.id=e.product_id "
        f"WHERE p.platform NOT IN ({skip}) GROUP BY e.product_id HAVING COUNT(*) >= 100").fetchall()]

    # korumayı uygula
    prot = _protected(db, sorted({i for k in c for i in c[k]}))
    skipped = {}
    for k in list(c):
        keep = [i for i in c[k] if i not in prot]
        skipped[k] = len(c[k]) - len(keep)
        c[k] = keep

    # aynı barkod (koruma yok: eskiden de yoktu, en iyi kopya kalır)
    dup = []
    groups = db.execute(
        f"SELECT platform, barcode FROM products WHERE barcode ~ '^[0-9]{{8,14}}$' "
        f"AND platform NOT IN ({skip}) GROUP BY platform, barcode HAVING COUNT(*) > 1").fetchall()
    for g in groups:
        ids = [r["id"] for r in db.execute(
            "SELECT id FROM products WHERE platform=? AND barcode=?", (g["platform"], g["barcode"])).fetchall()]
        ids.sort(key=lambda i: _barcode_rank(db, i), reverse=True)
        dup.extend(ids[1:])
    c["ayni_barkod"] = dup
    skipped["ayni_barkod"] = 0
    return c, skipped


def main():
    uygula = "--uygula" in sys.argv
    db = get_db()
    cand, skipped = _candidates(db)
    seen, result = set(), {}
    for k in ("olu_link", "kaldirildi", "cok_hata", "ayni_barkod", "stok_yok"):
        ids = [i for i in dict.fromkeys(cand[k]) if i not in seen][:LIMITS[k]]
        seen.update(ids)
        sample = [dict(r) for r in db.execute(
            "SELECT id, platform, substr(title,1,50) AS title FROM products WHERE id = ANY(?) LIMIT 5",
            (ids[:5],)).fetchall()] if ids else []
        result[k] = {"aday": len(cand[k]), "silinecek": len(ids), "korumadan_atlanan": skipped.get(k, 0),
                     "ornek": sample, "silinen": 0, "hata": 0}
        if uygula:
            from routers.admin import _delete_product_cascade
            for pid in ids:
                try:
                    _delete_product_cascade(db, pid, k)
                    result[k]["silinen"] += 1
                except Exception as e:
                    db.rollback()
                    result[k]["hata"] += 1
                    print(f"HATA #{pid}: {e}", file=sys.stderr)
    print(json.dumps({"uygulandi": uygula, "sonuc": result}, ensure_ascii=False, indent=1, default=str))


if __name__ == "__main__":
    main()

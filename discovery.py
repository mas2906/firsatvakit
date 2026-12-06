#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Kampanya sayfası keşfi (Hepsiburada, N11) - yeni ürün linklerini toplar.

Neden yerelde: VPS'ten e-ticaret siteleri 403 veriyor; sayfalar Ubuntu'daki scraper
makinesinden curl_cffi ile çekilir. Liste sayfası başına tek istek (ürün sayfasına gidilmez).
Kaynaklar ve ürün linki kalıpları SOURCES içinde; sayfa yapısı değişirse yalnızca burası değişir.

Deneme (hiçbir şey eklemez, sonucu discovery_raporlari/ altına yazar):
    python discovery.py            # tüm kaynaklar
    python discovery.py n11        # tek platform
"""
import json
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from curl_cffi import requests as cr

MAX_PER_SOURCE = 100
SOURCES = {
    "hepsiburada": {
        "pages": ["https://www.hepsiburada.com/kampanyalar"],
        "pattern": r'https://www\.hepsiburada\.com/[a-z0-9-]+-(?:p|pm)-[A-Za-z0-9]+',
        "prefix": "",
    },
    "n11": {
        "pages": ["https://www.n11.com/super-firsatlar"],
        "pattern": r'/urun/[a-z0-9-]+-\d{5,}',
        "prefix": "https://www.n11.com",
    },
}


def extract(platform: str, html: str, limit: int = MAX_PER_SOURCE) -> list[str]:
    src = SOURCES[platform]
    seen, out = set(), []
    for m in re.finditer(src["pattern"], html):
        u = src["prefix"] + m.group(0)
        if u not in seen:
            seen.add(u)
            out.append(u)
        if len(out) >= limit:
            break
    return out


def discover(platform: str) -> dict:
    src = SOURCES[platform]
    urls, errors = [], []
    for page in src["pages"]:
        try:
            r = cr.get(page, impersonate="chrome", timeout=30)
            if r.status_code != 200:
                errors.append(f"{page}: HTTP {r.status_code}")
                continue
            for u in extract(platform, r.text):
                if u not in urls:
                    urls.append(u)
        except Exception as e:
            errors.append(f"{page}: {e}")
        time.sleep(random.uniform(2, 4))
    return {"platform": platform, "count": len(urls), "urls": urls[:MAX_PER_SOURCE], "errors": errors}


if __name__ == "__main__":
    plats = sys.argv[1:] or list(SOURCES)
    out_dir = Path(__file__).parent / "discovery_raporlari"
    out_dir.mkdir(exist_ok=True)
    res = [discover(p) for p in plats]
    f = out_dir / f"kesif_{datetime.now():%Y-%m-%d_%H%M}.json"
    f.write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    for r in res:
        print(r["platform"], r["count"], r["errors"])
    print("->", f)

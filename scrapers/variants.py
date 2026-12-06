"""Trendyol / Hepsiburada / N11 sayfalarından varyant listesi çıkarır (ek istek yok, aynı HTML).

Dönüş: [{"label", "url", "price", "available", "kind", "current"}]
  kind="product": ayrı sayfası/linki olan renk/model varyantı → VPS bunu ürün olarak ekler
  kind="size"   : beden/numara → ürün OLMAZ, yalnız detay sayfasında liste (fiyat + stok)
Hata olursa [] döner; varyant çıkarılamaması ana taramayı asla bozmaz.
"""
import json
import re
from typing import Optional

MAX_ITEMS = 60
# Beden benzeri özellik adları: bunlar ürün değil, liste olarak gösterilir
_SIZE_RE = re.compile(r"beden|numara|ölçü|olcu|boyut|size|ebat", re.I)


def _balanced(text: str, start: int) -> Optional[str]:
    """text[start] '{' veya '[' ise dengeli JSON parçasını döndürür (string/escape duyarlı)."""
    open_ch = text[start]
    close_ch = "}" if open_ch == "{" else "]"
    depth = 0
    in_str = esc = False
    for i in range(start, len(text)):
        c = text[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
        elif c == '"':
            in_str = True
        elif c == open_ch:
            depth += 1
        elif c == close_ch:
            depth -= 1
            if depth == 0:
                return text[start:i + 1]
    return None


def _num(v) -> Optional[float]:
    try:
        f = float(v)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def hb_variants(html: str) -> list:
    """Hepsiburada: sayfadaki "variants":[{sku,url,price,isInStock,properties:[…]}]."""
    try:
        i = html.find('"variants":[{"isDefault"')
        if i < 0:
            return []
        raw = _balanced(html, i + len('"variants":'))
        items = json.loads(raw) if raw else []
    except Exception:
        return []
    rows = []
    for v in items:
        if not isinstance(v, dict) or not v.get("url"):
            continue
        props = []
        for p in v.get("properties") or []:
            name = str(p.get("displayName") or p.get("name") or "")
            val = str((p.get("valueObject") or {}).get("actualValue") or "").strip()
            if name and val:
                props.append((name, val))
        size_vals = [val for n, val in props if _SIZE_RE.search(n)]
        other_vals = [val for n, val in props if not _SIZE_RE.search(n)]
        rows.append({"url": v["url"].split("?")[0], "price": _num(v.get("price")),
                     "available": bool(v.get("isInStock")), "default": bool(v.get("isDefault")),
                     "size": " / ".join(size_vals), "other": " / ".join(other_vals)})
    if len(rows) < 2:
        return []
    cur = next((r for r in rows if r["default"]), rows[0])
    out, seen_other = [], set()
    for r in rows:
        if r["other"] == cur["other"]:
            if not r["size"]:
                continue
            out.append({"label": r["size"], "url": r["url"], "price": r["price"],
                        "available": r["available"], "kind": "size", "current": r is cur})
        elif r["other"] not in seen_other:     # başka renk/model: ürün olarak, renk başına tek kayıt
            seen_other.add(r["other"])
            out.append({"label": r["other"], "url": r["url"], "price": r["price"],
                        "available": r["available"], "kind": "product", "current": False})
    return out[:MAX_ITEMS] if len(out) >= 2 else []


def n11_variants(html: str) -> list:
    """N11: productStore.productAttributeGroup (başka renk/model sayfaları) + product.skus (numaralar)."""
    try:
        i = html.find("__INITIAL_STATE__=")
        if i < 0:
            return []
        j = html.index("{", i)
        raw = _balanced(html, j)
        store = (json.loads(raw) or {}).get("productStore") or {}
    except Exception:
        return []
    out = []
    grp = store.get("productAttributeGroup") or {}
    attrs = {a.get("key"): a.get("value") for a in ((store.get("product") or {}).get("productAttributes") or [])
             if isinstance(a, dict)}
    cur_val = attrs.get(grp.get("groupAttributeName"))
    for p in grp.get("products") or []:
        url = p.get("productUnificationUrl")
        if not url:
            continue
        is_cur = p.get("groupAttributeValue") == cur_val
        out.append({"label": str(p.get("groupAttributeValue") or ""), "url": url.split("?")[0], "price": None,
                    "available": not p.get("outOfStock"), "kind": "size" if _SIZE_RE.search(str(grp.get("groupAttributeName") or "")) else "product",
                    "current": is_cur})
    for s in (store.get("product") or {}).get("skus") or []:
        names = [a.get("name") for a in (s.get("skuAttributes") or []) if a.get("name")]
        if not names:
            continue
        out.append({"label": " / ".join(str(n) for n in names), "url": None,
                    "price": _num(s.get("displayPriceNumber") or s.get("price")),
                    "available": not s.get("outOfStock"), "kind": "size", "current": False})
    return out[:MAX_ITEMS] if len(out) >= 2 else []


def ty_variants(html: str) -> list:
    """Trendyol: product.variants = beden listesi (itemNumber, value, inStock, price). Renk grubu sayfada yok."""
    try:
        i = html.find('"productGroupId"')
        if i < 0:
            return []
        st = html.rfind('"product":{', 0, i)
        raw = _balanced(html, st + len('"product":'))
        product = json.loads(raw)
    except Exception:
        return []
    out = []
    for v in product.get("variants") or []:
        if not isinstance(v, dict) or not (v.get("beautifiedValue") or v.get("value")):
            continue
        # item: bedene özel sayfa için ?itemNumber=<item> (2026-11-25 denemesi: sayfa o bedeni seçili açar,
        # fiyat o bedenin fiyatı olur). VPS bunu beden ürünü olarak ekler.
        out.append({"label": str(v.get("beautifiedValue") or v.get("value")), "url": None,
                    "item": v.get("itemNumber"),
                    "price": _num((v.get("price") or {}).get("value")),
                    "available": bool(v.get("inStock")), "kind": "size", "current": bool(v.get("isSelected"))})
    return out[:MAX_ITEMS] if len(out) >= 2 else []


def attach(data: Optional[dict], html: str, platform: str) -> Optional[dict]:
    """Ayrıştırılmış sonuca varyantları ekler; her hatada sonucu olduğu gibi döndürür."""
    if not data or not isinstance(data, dict):
        return data
    try:
        fn = {"hepsiburada": hb_variants, "n11": n11_variants, "trendyol": ty_variants}[platform]
        v = fn(html)
        if v:
            data["variants"] = v
    except Exception:
        pass
    return data

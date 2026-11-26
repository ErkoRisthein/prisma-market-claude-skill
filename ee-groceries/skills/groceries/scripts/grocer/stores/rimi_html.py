"""Rimi pages -> plain JSON: the product API Rimi does not have.

This is the only module that knows Rimi's markup. Everything returns dicts with English keys and
parsed numbers; `rimi.py` maps them onto the store-neutral records. When Rimi changes its HTML,
fix it here and in tests/test_rimi_html.py; nothing else should need to change.

Anchors, most stable first: embedded JSON (schema.org JSON-LD, `data-gtm-eec-product`,
`data-gallery`), `data-*` attributes and form field names, then visible text. Styling classes are
used only where Rimi offers nothing better (`card__*`, which is their BEM component naming).
"""
from __future__ import annotations

import json
import re

from selectolax.lexbor import LexborHTMLParser

from ..units import parse_kcal, parse_number

BASE = "https://www.rimi.ee"
IMAGE_TRANSFORM = "b_white,c_fit,f_jpg,h_960,q_auto,w_960"
NUTRIENTS = {  # label on Rimi's table -> our key
    "energiasisaldus": "kcal", "rasvad": "fat", "millest küllastunud rasvhapped": "saturated_fat",
    "süsivesikud": "carbs", "millest suhkrud": "sugar", "kiudained": "fibre", "valgud": "protein", "sool": "salt",
}
DETAIL_LABELS = {"Päritolumaa": "origin", "Kaubamärk": "brand", "Tootja": "manufacturer", "Kogus": "pack_size"}


def _text(node) -> str:
    return re.sub(r"\s+", " ", node.text(separator=" ")).strip() if node is not None else ""


def _money(text: str | None) -> float | None:
    """'0.67 € per tk', 'Tavahind: 2,19 €', '4,29 €/kg' -> float."""
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*€", text or "")
    return float(m.group(1).replace(",", ".")) if m else None


def _per_unit(text: str | None) -> str | None:
    m = re.search(r"(?:per|/)\s*(kg|l|tk)\b", text or "", re.I)
    return m.group(1).lower() if m else None


def image_url(url: str | None) -> str | None:
    """Swap Cloudinary's transform for a large JPEG (Claude can read it; webp is not guaranteed)."""
    if not url:
        return None
    return re.sub(r"/image/upload/[^/]+/", f"/image/upload/{IMAGE_TRANSFORM}/", url, count=1)


def _gtm(node) -> dict:
    try:
        return json.loads(node.attributes.get("data-gtm-eec-product") or "{}")
    except ValueError:
        return {}


def card(node) -> dict:
    """One product card (`.js-product-container`) from search, category, favorites or a product page."""
    gtm = _gtm(node)
    price_text = _text(node.css_first(".card__price .sr-only"))
    old = node.css_first(".card__old-price .sr-only")
    label = node.css_first(".price-label")
    loyalty = None
    if label is not None and label.css_first('img[src*="rimi-card"]') is not None:
        major, cents = _text(label.css_first(".major")), _text(label.css_first(".cents"))
        loyalty = float(f"{major}.{cents or '0'}") if major.isdigit() else _money(_text(label))
    # Cards say "Hind ühiku kohta: 3,35 €/kg" in .card__price-per; product pages use .price-per.
    per = (_text(node.css_first(".card__price-per .sr-only")) or _text(node.css_first(".card__price-per"))
           or _text(node.css_first(".price-per")))
    available = node.css_first("form.js-counter") is not None or bool(price_text)
    if "Ei ole saadaval" in per:
        available, per = False, ""
    link = node.css_first("a.card__url")
    img = node.css_first("img[data-src]") or node.css_first("img[src*='cloudinary']")
    # The visible counter input carries the rules; product pages also have a hidden add-to-cart input.
    amount = node.css_first("input[name=amount][data-unit]") or node.css_first("input[name=amount]")
    step = node.css_first("form.js-counter input[name=step]") or node.css_first("input[name=step]")
    price = _money(price_text)
    regular = _money(_text(old)) if old is not None else None
    sale_unit = (amount.attributes.get("data-unit") if amount is not None else None) or _per_unit(price_text)
    return {
        "id": node.attributes.get("data-product-code") or str(gtm.get("id") or ""),
        "name": _text(node.css_first(".card__name")) or gtm.get("name"),
        "category_code": (gtm.get("category") or "").split("/")[0] or None,
        "brand": gtm.get("brand"),
        "price": price,
        "sale_unit": sale_unit,
        "regular_price": regular if regular and price and regular > price else None,
        "loyalty_price": loyalty if loyalty and price and loyalty < price else None,
        "unit_price": _money(per),
        "unit_price_unit": _per_unit(per),
        "available": available,
        "url": BASE + link.attributes["href"] if link is not None and link.attributes.get("href", "").startswith("/") else None,
        "image": image_url(img.attributes.get("data-src") or img.attributes.get("src")) if img is not None else None,
        "step": parse_number(step.attributes.get("value")) if step is not None else None,
        "min": parse_number(amount.attributes.get("min")) if amount is not None else None,
        "max": parse_number(amount.attributes.get("max")) if amount is not None else None,
    }


def cards(html: str) -> list[dict]:
    tree = LexborHTMLParser(html or "")
    return [card(n) for n in tree.css(".js-product-container[data-product-code]") if not n.css_matches(".js-gift-container")]


def _details_html(page: str) -> str | None:
    """The 'details' tab is a JS string literal inside an inline script."""
    m = re.search(r"identifier: 'details',.*?html: (\".*?\"),\n", page, re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(1))
    except ValueError:
        return None


def _section_after(heading) -> str | None:
    node = heading.next
    while node is not None and (node.tag == "-text" and not node.text(strip=True)):
        node = node.next
    if node is None or node.tag in ("h2", "h3"):
        return None
    return _text(node) or None


def _nutrition(details) -> dict | None:
    rows = details.css(".product__table table tr")
    out = {}
    per = None
    for tr in rows:
        cells = [_text(td) for td in tr.css("td, th")]
        if len(cells) < 2:
            continue
        label = cells[0].lower()
        if label.startswith("toiteväärtus"):
            per = re.sub(r"^Kogus\s+|\s+kohta$", "", cells[1])
            continue
        key = NUTRIENTS.get(label)
        if key:
            out[key] = parse_kcal(cells[1]) if key == "kcal" else parse_number(cells[1])
    if not out:
        return None
    return {"per": per or "100 g/ml", **out}


def product_page(page: str) -> dict:
    tree = LexborHTMLParser(page)
    ld = {}
    for script in tree.css('script[type="application/ld+json"]'):
        try:
            data = json.loads(script.text(), strict=False)   # Rimi leaves raw newlines/tabs inside strings
        except ValueError:
            continue
        if isinstance(data, dict) and data.get("@type") == "Product":
            ld = data
            break
    offer = ld.get("offers") or {}
    embedded = tree.css_first(".js-product-container[data-product-code]")      # the page's main product
    product_id = str(ld.get("sku") or (embedded.attributes.get("data-product-code") if embedded is not None else ""))
    base = card(embedded) if embedded is not None else {}
    gallery = tree.css_first("[data-product-gallery]")
    images = []
    if gallery is not None:
        try:
            images = [image_url(g.get("zoom") or g.get("main")) for g in json.loads(gallery.attributes.get("data-gallery") or "[]")]
        except ValueError:
            images = []
    images = images or [image_url(i) for i in ld.get("image") or []]
    details_html = _details_html(page)
    details = LexborHTMLParser(details_html) if details_html else None
    facts, sections = {}, {}
    if details is not None:
        for item in details.css("dl .item"):
            label = _text(item.css_first("dt"))
            if label in DETAIL_LABELS:
                facts[DETAIL_LABELS[label]] = _text(item.css_first("dd")) or None
        for h in details.css("h3.heading"):
            sections[_text(h)] = _section_after(h)
    return {
        **base,
        "id": product_id or base.get("id"),
        "name": ld.get("name") or base.get("name") or _text(tree.css_first("h1")) or None,
        "price": parse_number(offer.get("price")) if offer.get("price") is not None else base.get("price"),
        "available": str(offer.get("availability", "")).endswith("InStock") if offer else base.get("available"),
        "brand": facts.get("brand") or base.get("brand"),
        "origin": facts.get("origin"),
        "manufacturer": facts.get("manufacturer"),
        "pack_size": facts.get("pack_size"),
        "description": sections.get("Toote andmed") or (ld.get("description") or None),
        "ingredients": sections.get("Koostisosad"),
        "storage": sections.get("Lisainfo"),
        "nutrition": _nutrition(details) if details is not None else None,
        "images": [i for i in images if i],
        "url": offer.get("url", "").replace("/epood/tooted/", "/epood/ee/tooted/") or base.get("url"),
    }


def cart(side_cart_html: str, categories_html: str | None = None) -> dict:
    """The side cart (from /epood/cart/recalculated) plus substitution state (categories-and-summary)."""
    tree = LexborHTMLParser(side_cart_html or "")
    flags = {}
    if categories_html:
        for box in LexborHTMLParser(categories_html).css("input.js-substitutable"):
            code = (box.attributes.get("id") or "").removeprefix("substitutable_")
            flags[code] = "checked" in box.attributes
    lines = []
    for node in tree.css("[data-product-code]"):
        code = node.attributes.get("data-product-code")
        gift = node.css_matches(".js-gift-container")
        if not gift and not node.css_matches(".js-product-container"):
            continue
        gtm = _gtm(node)
        amount = node.css_first("input[name=amount]")
        total = tree.css_first(f"#cart-entry-price-{code}")
        qty = parse_number(amount.attributes.get("value")) if amount is not None else (1.0 if gift else gtm.get("quantity"))
        lines.append({
            "id": code, "name": gtm.get("name") or _text(node.css_first(".side-card__name")) or None,
            "qty": float(qty) if qty is not None else None,
            "unit": amount.attributes.get("data-unit") if amount is not None else "tk",
            "total": _money(_text(total)) if total is not None else (0.0 if gift else None),
            "gift": gift, "substitution_allowed": flags.get(code),
        })
    rows = [_text(r) for r in tree.css(".side-cart__summary .row")]
    find = lambda pattern: next((_money(r) for r in rows if re.search(pattern, r, re.I)), None)
    return {"lines": lines, "total": find(r"^Kokku"), "packaging_fee": find(r"Pakkimise tasu"),
            "missing_to_minimum": find(r"miinimum"), "messages": rows}


def pickup_stores(html: str) -> list[dict]:
    tree = LexborHTMLParser(html)
    out = []
    for box in tree.css('input[name="store"]'):
        holder = box.parent
        while holder is not None and holder.css_first(".location-title") is None:
            holder = holder.parent
        if holder is None:
            continue
        out.append({"code": box.attributes.get("value"), "name": _text(holder.css_first(".location-title")),
                    "address": _text(holder.css_first(".location-subtitle")) or None,
                    "type": _text(holder.css_first(".pickup-type")) or None})   # Väljastuspunkt / Rimi Drive
    return out


def favorite_categories(data: dict) -> list[dict]:
    return [{"code": c.get("code"), "name": c.get("name"), "count": c.get("itemCount"), "url": c.get("productsUrl")}
            for c in data.get("categories") or []]


def form_token(html: str) -> str | None:
    """Laravel's per-session `_token` from any server-rendered form."""
    node = LexborHTMLParser(html or "").css_first('input[name="_token"]')
    return node.attributes.get("value") if node is not None else None


def slot_dates(html: str) -> list[str]:
    """Dates offered by the slot modal's date picker."""
    return [i.attributes.get("value") for i in LexborHTMLParser(html or "").css('input[name="date"][type="radio"]')]


def selected_date(html: str) -> str | None:
    """The date whose times the modal currently shows (the checked date radio)."""
    node = LexborHTMLParser(html or "").css_first('input[name="date"][type="radio"][checked]')
    return node.attributes.get("value") if node is not None else None


def time_slots(html: str, date: str) -> list[dict]:
    """Time radios of the slot modal (full modal or the fragment returned when changing the date)."""
    out = []
    for box in LexborHTMLParser(html or "").css('input[name="time_id"]'):
        row = box.parent
        while row is not None and row.css_first(".value__price, .value__availability") is None:
            row = row.parent
        label = _text(box.parent.css_first("label")) if box.parent is not None else ""
        start, _, end = label.partition(" - ")
        price = _money(_text(row.css_first(".value__price"))) if row is not None else None
        note = _text(row.css_first(".value__availability")) if row is not None else ""
        out.append({"id": box.attributes.get("value"), "start": f"{date}T{start.strip()}" if start else None,
                    "end": f"{date}T{end.strip()}" if end else None, "available": "disabled" not in box.attributes,
                    "price": price, "note": note or None})
    return out


def address_form(html: str) -> dict | None:
    """The logged-in 'choose a saved delivery address' form: where to post it and which address is selected."""
    tree = LexborHTMLParser(html or "")
    form = tree.css_first("form.js-user-address-form")
    if form is None:
        return None
    radios = form.css('input[name="saved_address"]')
    if not radios:
        return None
    chosen = next((r for r in radios if "checked" in r.attributes), radios[0])
    token = form.css_first('input[name="_token"]')
    return {"action": form.attributes.get("action"), "token": token.attributes.get("value") if token is not None else None,
            "address_id": chosen.attributes.get("value"), "addresses": [r.attributes.get("value") for r in radios]}


def reservation_summary(wizard_html: str, date: str) -> dict:
    """'Tarneaeg: Nov. 28., 08:00 - 09:00 … Broneering on aktiivne 59:52' -> times and seconds left."""
    text = _text(LexborHTMLParser(wizard_html or "").body) if wizard_html else ""
    times = re.search(r"Tarneaeg:.*?(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})", text)
    left = re.search(r"aktiivne\s+(\d+):(\d{2})", text)
    return {"start": f"{date}T{times.group(1).zfill(5)}" if times else None,
            "end": f"{date}T{times.group(2).zfill(5)}" if times else None,
            "seconds_left": int(left.group(1)) * 60 + int(left.group(2)) if left else None}

"""Selver (selver.ee): Vue Storefront + Magento, all JSON.

Search ranking comes from Klevu (the site's own search box), product details from the Vue
Storefront Elasticsearch catalogue, live availability from the stock service. The cart is a
Magento quote held server-side under a token we keep in the state file, so it works with plain
HTTP; the share link opens it in a browser. See docs/api/selver.md.
"""
from __future__ import annotations

import base64
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from ..auth import BrowserLogin
from ..http import HttpError
from ..items import ItemSpec, format_items
from ..text import strip_tags
from ..models import (BrowserStep, Card, Cart, CartLine, Category, Location, Nutrition, Order, OrderLine, Product,
                      Reservation, SearchResult, Slot)
from ..units import parse_kcal, parse_number, parse_pack_size, snap_qty
from .base import AuthRequired, Store, StoreError

BASE = "https://www.selver.ee"
CATALOG = f"{BASE}/api/catalog/vue_storefront_catalog_et"
KLEVU_URL = "https://eucs3v2.ksearchnet.com/cs/v2/search"
KLEVU_KEY = "klevu-14410928010151845"   # public, client-side key used by selver.ee itself
ROOT_CATEGORY_ID = 3                    # "e-Selver"
IMAGE_SIZE = 800
BASE_CUSTOMER_GROUP = 1                 # logged in, no personal discount
KLEVU_SORT = {"relevance": "RELEVANCE", "price": "PRICE_ASC", "price-desc": "PRICE_DESC", "unit-price": "RELEVANCE"}
PRODUCT_FIELDS = [
    "sku", "name", "final_price_incl_tax", "price_incl_tax", "original_price_incl_tax", "prices", "unit_price",
    "product_volume", "product_weight_step", "product_main_ean", "product_nutr_energy", "product_nutr_proteins",
    "product_nutr_carbohydrates", "product_nutr_sugars", "product_nutr_fats", "product_nutr_fats_acids",
    "product_nutr_salt", "product_ingrediens", "product_allergens", "product_age_restricted", "image",
    "url_path", "slug", "category", "stock.product_id", "status",
]
CATEGORY_FIELDS = ["id", "name", "parent_id", "url_path", "slug", "product_count", "children_count", "include_in_menu", "position"]


def _brand_from_name(name: str) -> str | None:
    """Selver names read 'Kodujuust 5%, ALMA, 200 g': the brand is the upper-case segment."""
    parts = [p.strip() for p in name.split(",")]
    for part in reversed(parts[1:]):
        letters = [c for c in part if c.isalpha()]
        if letters and all(c.isupper() for c in letters) and not re.fullmatch(r"\d*\s*(KG|G|L|ML|TK)", part):
            return part
    return None


def _group_prices(raw: dict, group: int = BASE_CUSTOMER_GROUP) -> tuple[float | None, float | None, float | None]:
    """(price, regular price, this customer's own lower price) from the per-customer-group price list.

    Group 0 is the anonymous shopper, group 1 the basic logged-in customer. Selver also gives some
    groups personal discounts, so only the customer's own group says what they will pay. The catalogue
    proxy blanks the computed *_incl_tax fields when `_source` limits the fields, so this list is the
    source of truth.
    """
    rows = {r.get("customer_group_id") or 0: r for r in raw.get("prices") or []}
    guest = rows.get(0) or {}
    price, regular = guest.get("final_price"), guest.get("original_price")
    loyalty = (rows.get(group) or {}).get("final_price")
    if loyalty is not None and (price is None or loyalty >= price - 0.001):
        loyalty = None
    return price, regular, loyalty


def build_product(raw: dict | None, klevu: dict | None = None, stock: dict | None = None,
                  group: int = BASE_CUSTOMER_GROUP) -> Product:
    raw, klevu = raw or {}, klevu or {}
    name = raw.get("name") or klevu.get("name") or ""
    group_price, group_regular, loyalty = _group_prices(raw, group)
    price = group_price or raw.get("final_price_incl_tax") or raw.get("price_incl_tax") or parse_number(klevu.get("salePrice"))
    price = round(price, 2) if price is not None else None
    regular = group_regular or raw.get("original_price_incl_tax") or parse_number(klevu.get("price"))
    regular = round(regular, 2) if regular and price and regular > price + 0.001 else None
    step = parse_number(raw.get("product_weight_step"))
    if not step and stock and stock.get("enable_qty_increments") and stock.get("qty_increments"):
        step = float(stock["qty_increments"])
    step = step or 1.0
    min_qty = max(float(stock.get("min_sale_qty") or 0), step) if stock else step
    by_weight = step < 1
    _, unit = parse_pack_size(raw.get("product_volume") or name)
    if by_weight or (raw.get("unit_price") and unit is None):
        unit = unit or "kg"
    if stock is not None:
        in_stock = bool(stock.get("is_in_stock"))
    elif klevu.get("inStock"):
        in_stock = klevu["inStock"] == "yes"
    else:
        in_stock = None
    url_path = raw.get("url_path") or raw.get("slug")
    image = raw.get("image")
    real_cats = [c.get("name") for c in raw.get("category") or [] if str(c.get("is_virtual")).lower() == "false"]
    nutrition = Nutrition(
        kcal=parse_kcal(raw.get("product_nutr_energy")), protein=parse_number(raw.get("product_nutr_proteins")),
        carbs=parse_number(raw.get("product_nutr_carbohydrates")), sugar=parse_number(raw.get("product_nutr_sugars")),
        fat=parse_number(raw.get("product_nutr_fats")), saturated_fat=parse_number(raw.get("product_nutr_fats_acids")),
        salt=parse_number(raw.get("product_nutr_salt")))
    return Product(
        store="selver", id=raw.get("sku") or klevu.get("sku") or "", name=name, price=price, regular_price=regular,
        discount_pct=round((1 - price / regular) * 100) if regular else None,
        loyalty_price=round(loyalty, 2) if loyalty else None, unit_price=raw.get("unit_price"), unit=unit,
        pack_size=raw.get("product_volume"), sold_by_weight=by_weight, qty_step=step, min_qty=min_qty,
        in_stock=in_stock, ean=raw.get("product_main_ean"), brand=_brand_from_name(name),
        category=real_cats[0] if real_cats else None,
        url=f"{BASE}/{url_path}" if url_path else klevu.get("url"),
        image=f"{BASE}/img/{IMAGE_SIZE}/{IMAGE_SIZE}/resize{image}" if image else klevu.get("imageUrl") or klevu.get("image"),
        nutrition=None if nutrition.is_empty() else nutrition,
        ingredients=strip_tags(raw.get("product_ingrediens")), allergens=strip_tags(raw.get("product_allergens")),
        age_restricted=bool(raw.get("product_age_restricted")) or None)


def _slot_times(date: str, time_id: str) -> tuple[str, str]:
    start, end = (int(x) for x in time_id.split("-"))
    return f"{date}T{start:02d}:00", f"{date}T{end:02d}:00"


def _jwt_expiry(token: str | None) -> int | None:
    try:
        payload = token.split(".")[1]
        return int(json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"])
    except (AttributeError, IndexError, KeyError, ValueError, TypeError):
        return None


class SelverStore(Store):
    id = "selver"
    name = "Selver"
    home_url = BASE
    notes = ["Bag fee 0.50 EUR (paper or plastic)", "Courier 4.90-5.90 EUR per slot (no free-delivery threshold), pickup points free"]
    browser_login = BrowserLogin(
        url=f"{BASE}/",
        logged_in_js="localStorage.getItem('shop/user/current-token')",
        storage_keys=["shop/user/current-token", "shop/user/current-refresh-token"],
        hint="click 'Logi sisse e-Selverisse', choose Erakliendina, then Smart-ID, and confirm on the phone",
        stay_on_hosts=["selver.ee", "partnerkaart.ee"])
    session_storage = {"shop/user/current-token": "token", "shop/user/current-refresh-token": "refresh_token"}

    # -- session ----------------------------------------------------------------

    def _user_token(self) -> str | None:
        """The customer token, refreshed when it is about to expire."""
        token = self.state.get("token")
        if not token:
            return None
        exp = _jwt_expiry(token)
        if exp is not None and exp < time.time() + 60:
            token = self._refresh()
        return token

    def _refresh(self) -> str | None:
        refresh = self.state.get("refresh_token")
        if not refresh:
            return None
        data = self.http.post_json(f"{BASE}/api/user/refresh", json={"refreshToken": refresh}, allow_error=True)
        token = data.get("result") if isinstance(data, dict) and data.get("code") == 200 else None
        if isinstance(token, str) and token:
            self.state.update(token=token)
            return token
        self.state.delete("token")
        return None

    def auth_status(self):
        token = self._user_token()
        if not token:
            return {"store": self.id, "logged_in": False}
        me = self._api("GET", "/api/user/me", params={"token": token}, allow_error=True)
        if isinstance(me, dict) and "code" in me:          # rejected: try one refresh
            token = self._refresh()
            me = self._api("GET", "/api/user/me", params={"token": token}, allow_error=True) if token else None
            if not isinstance(me, dict) or "code" in me:
                return {"store": self.id, "logged_in": False, "note": "session expired; run `groceries auth selver login`"}
        self._remember_group(me)
        exp = _jwt_expiry(self.state.get("token"))
        return {"store": self.id, "logged_in": True, "name": f"{me.get('firstname', '')} {me.get('lastname', '')}".strip(),
                "expires": datetime.fromtimestamp(exp, timezone.utc).isoformat() if exp else None}

    def require_login(self):
        # Local check (expiry decoded from the JWT, refreshed if needed): no extra round trip per command.
        if not self._user_token():
            raise AuthRequired("Selver: not logged in. Run `groceries auth selver login` first.")

    def after_login(self):
        """Use the customer's own cart, the one selver.ee shows when logged in."""
        token = self.state.get("token")
        self.state.delete("customer_group")
        if token:
            cart = self._api("POST", "/api/cart/create", params={"token": token})
            if cart:
                self.state.update(cart=str(cart))

    def _me(self) -> dict:
        me = self._api("GET", "/api/user/me", params={"token": self._user_token()})
        self._remember_group(me)
        return me

    def _remember_group(self, me: dict) -> None:
        if me.get("group_id") is not None:
            self.state.update(customer_group=int(me["group_id"]))

    def _customer_group(self) -> int:
        """Whose prices to report: the account's group, looked up once and refreshed by every /user/me call."""
        if not self._user_token():
            return BASE_CUSTOMER_GROUP
        if self.state.get("customer_group") is None:
            try:
                self._me()
            except (HttpError, StoreError):
                pass   # prices are still useful without the personal discount
        return self.state.get("customer_group") or BASE_CUSTOMER_GROUP

    # -- HTTP helpers -----------------------------------------------------------

    def _token_params(self, cart: str) -> dict:
        # A guest cart is addressed by its own token; a customer cart by the customer token.
        return {"token": self._user_token() or cart, "cartId": cart}

    def _api(self, method: str, path: str, *, cart: str | None = None, body=None, params=None, allow_error=False):
        query = dict(params or {})
        if cart is not None:
            query.update(self._token_params(cart))
        data = self.http.send_json(method, f"{BASE}{path}", params=query or None, json=body, allow_error=True)
        if not isinstance(data, dict) or ("code" in data and data["code"] != 200):
            if allow_error:
                return data
            message = data.get("result") if isinstance(data, dict) else data
            raise StoreError(f"Selver: {message}")
        return data.get("result", data)

    # -- catalogue --------------------------------------------------------------

    def _klevu(self, query: str, limit: int, offset: int, sort: str) -> tuple[int, list]:
        body = {"context": {"apiKeys": [KLEVU_KEY]}, "recordQueries": [{
            "id": "q", "typeOfRequest": "SEARCH",
            "settings": {"query": {"term": query}, "limit": limit, "offset": offset,
                         "sort": KLEVU_SORT.get(sort, "RELEVANCE"), "typeOfRecords": ["KLEVU_PRODUCT"]}}]}
        data = self.http.post_json(KLEVU_URL, json=body, retries=1)
        result = (data.get("queryResults") or [{}])[0]
        return (result.get("meta") or {}).get("totalResultsFound", 0), result.get("records") or []

    def _catalog(self, query: dict, size: int, offset: int = 0) -> dict:
        body = {"query": query, "size": size, "from": offset, "_source": PRODUCT_FIELDS}
        return self.http.post_json(f"{CATALOG}/product/_search", json=body, retries=2)   # read-only POST

    def _stock(self, skus: list[str]) -> dict:
        """Live stock keyed by product_id. One unknown SKU fails the whole call, so failures are tolerated."""
        if not skus:
            return {}
        try:
            data = self.http.get_json(f"{BASE}/api/stock/list", params={"skus": ",".join(skus)}, safe=",", retries=1)
        except HttpError:
            return {}
        rows = data.get("result") if isinstance(data, dict) and data.get("code") == 200 else []
        return {int(r["product_id"]): r for r in rows or [] if r.get("product_id") is not None}

    def _hydrate(self, skus: list[str], eans: list[str] = ()) -> list[dict]:
        should = []
        if skus:
            should.append({"terms": {"sku": list(skus)}})
        if eans:
            should.append({"terms": {"product_main_ean": list(eans)}})
        if not should:
            return []
        data = self._catalog({"bool": {"should": should, "minimum_should_match": 1}}, size=len(skus) + len(eans) * 2)
        return [h["_source"] for h in (data.get("hits") or {}).get("hits", [])]

    def _with_stock(self, raws: list[dict], klevu: dict | None = None) -> list[Product]:
        stock = self._stock([r["sku"] for r in raws])
        klevu = klevu or {}
        group = self._customer_group()
        return [build_product(r, klevu.get(r["sku"]), stock.get((r.get("stock") or {}).get("product_id")), group) for r in raws]

    def search(self, query, limit=10, offset=0, sort="relevance"):
        try:
            total, records = self._klevu(query, limit, offset, sort)
        except HttpError:
            records = None
        if records is None:
            data = self.http.get_json(f"{CATALOG}/product/_search", params={"q": query, "size": limit, "from": offset})
            hits = data.get("hits") or {}
            raw_total = hits.get("total")
            products = self._with_stock([h["_source"] for h in hits.get("hits", [])])
            total = raw_total.get("value") if isinstance(raw_total, dict) else raw_total
        else:
            skus = [r["sku"] for r in records]
            with ThreadPoolExecutor(max_workers=2) as pool:
                raws_future = pool.submit(self._hydrate, skus)
                stock_future = pool.submit(self._stock, skus)
                raws = {r["sku"]: r for r in raws_future.result()}
                stock = stock_future.result()
            if not stock and raws:
                stock = self._stock([s for s in skus if s in raws])
            group = self._customer_group()
            products = []
            for rec in records:
                raw = raws.get(rec["sku"])
                pid = ((raw or {}).get("stock") or {}).get("product_id")
                products.append(build_product(raw, rec, stock.get(pid), group))
        if sort == "unit-price":
            products.sort(key=lambda p: (p.unit_price is None, p.unit_price or 0))
        return SearchResult(store=self.id, query=query, total=total, products=products, offset=offset)

    def products(self, ids):
        skus = [i for i in ids if not i.isdigit()]
        eans = [i for i in ids if i.isdigit()]
        found = self._with_stock(self._hydrate(skus, eans))
        by_key = {}
        for p in found:
            by_key[p.id] = p
            if p.ean:
                by_key[p.ean] = p
        ordered, seen = [], set()
        for i in ids:
            p = by_key.get(i)
            if p and p.id not in seen:
                ordered.append(p)
                seen.add(p.id)
        return ordered

    def images(self, product_id):
        p = self.product(product_id)
        return [p.image] if p.image else []

    # -- categories -------------------------------------------------------------

    def _category_search(self, query: dict, size: int = 200) -> list[dict]:
        body = {"query": query, "size": size, "sort": [{"position": "asc"}], "_source": CATEGORY_FIELDS}
        data = self.http.post_json(f"{CATALOG}/category/_search", json=body, retries=2)  # read-only POST
        return [h["_source"] for h in (data.get("hits") or {}).get("hits", [])]

    def _resolve_category(self, ref: str) -> dict:
        should = [{"term": {"url_path": ref}}, {"term": {"slug": ref}}]
        if ref.isdigit():
            should.append({"term": {"id": int(ref)}})
        found = self._category_search({"bool": {"should": should, "minimum_should_match": 1}}, size=1)
        if not found:
            raise StoreError(f"Selver: no category '{ref}'")
        return found[0]

    @staticmethod
    def _visible(c: dict) -> bool:
        return c.get("include_in_menu") in (1, True, "1") and bool(c.get("children_count") or c.get("product_count"))

    def _to_category(self, c: dict) -> Category:
        return Category(store=self.id, id=str(c["id"]), name=c["name"], slug=c.get("url_path") or c.get("slug"),
                        parent=str(c.get("parent_id")) if c.get("parent_id") else None,
                        count=c.get("product_count") or None)

    def categories(self, parent=None):
        parent_id = ROOT_CATEGORY_ID if parent is None else self._resolve_category(parent)["id"]
        rows = self._category_search({"bool": {"filter": [{"term": {"parent_id": parent_id}}, {"term": {"is_active": True}}]}})
        return [self._to_category(c) for c in rows if self._visible(c)]

    def category_tree(self, depth: int = 3):
        rows = self._category_search({"bool": {"filter": [{"term": {"is_active": True}}]}}, size=1000)
        nodes = {c["id"]: self._to_category(c) for c in rows if self._visible(c)}
        roots = []
        for c in rows:
            node = nodes.get(c["id"])
            if node is None:
                continue
            if c.get("parent_id") == ROOT_CATEGORY_ID:
                roots.append(node)
            elif c.get("parent_id") in nodes:
                nodes[c["parent_id"]].children.append(node)
        return roots

    def category(self, slug, limit=50, offset=0):
        cat = self._resolve_category(slug)
        query = {"bool": {"filter": [{"terms": {"category_ids": [cat["id"]]}}, {"term": {"status": 1}},
                                     {"terms": {"visibility": [2, 3, 4]}}]}}
        data = self._catalog(query, size=limit, offset=offset)
        hits = data.get("hits") or {}
        total = hits.get("total")
        products = self._with_stock([h["_source"] for h in hits.get("hits", [])])
        return SearchResult(store=self.id, query=cat.get("url_path") or slug,
                            total=total.get("value") if isinstance(total, dict) else total, products=products, offset=offset)

    # -- cart -------------------------------------------------------------------

    def _new_cart(self) -> str:
        user = self._user_token()
        token = self._api("POST", "/api/cart/create", params={"token": user} if user else None)
        if not isinstance(token, (str, int)):
            raise StoreError("Selver: could not create a cart")
        self.state.update(cart=str(token))
        return str(token)

    def _pull(self, cart: str) -> list[dict] | None:
        data = self._api("GET", "/api/cart/pull", cart=cart, allow_error=True)
        if isinstance(data, dict) and data.get("code") == 404:
            return None
        if isinstance(data, dict) and "code" in data:
            raise StoreError(f"Selver: {data.get('result')}")
        return data or []

    def _cart_lines(self, warnings: list[str]) -> tuple[str, list[dict]]:
        cart = self.state.get("cart")
        lines = self._pull(cart) if cart else None
        if lines is None:
            if cart:
                warnings.append("Selver had dropped the previous cart; started a new cart")
            cart = self._new_cart()
            lines = self._pull(cart) or []
        return cart, lines

    def cart_set(self, items):
        warnings: list[str] = []
        cart, lines = self._cart_lines(warnings)
        by_sku = {l["sku"]: l for l in lines}
        products = {}
        for p in self.products([i.id for i in items]):
            products[p.id] = p
            if p.ean:
                products[p.ean] = p
        additions, flags = [], {}
        for item in items:
            product = products.get(item.id)
            sku = product.id if product else item.id     # items may be given by EAN
            line = by_sku.get(sku)
            if item.qty <= 0:
                if line:
                    self._api("POST", "/api/cart/delete", cart=cart, body={"cartItem": {"item_id": line["item_id"]}})
                continue
            if product is None:
                warnings.append(f"{item.id}: not found at Selver, skipped")
                continue
            qty, adjusted = snap_qty(item.qty, product.qty_step or 1, product.min_qty)
            if adjusted:
                warnings.append(f"{item.id} {product.name}: quantity {item.qty:g} -> {qty:g} (steps of {product.qty_step:g})")
            if line is None:
                additions.append({"sku": sku, "qty": qty})
            elif abs(float(line["qty"]) - qty) > 1e-9:
                self._api("POST", "/api/cart/update", cart=cart,
                          body={"cartItem": {"item_id": line["item_id"], "sku": sku, "qty": qty, "quote_id": cart}})
            flags[sku] = 0 if item.replace else 1
        if additions:
            self._api("POST", "/api/ext/tkg-sales/cart/add-cart-items", cart=cart, body={"cartId": cart, "cartItems": additions},
                      params={"storeCode": "et"})
        if flags:
            ids = {l["sku"]: l["item_id"] for l in (self._pull(cart) or [])}
            entries = [{"item_id": ids[sku], "extension_attributes": {"tkg_do_not_replace": v}} for sku, v in flags.items() if sku in ids]
            if entries:
                # The cart-wide flag must always be sent (Selver answers 500 without it); per-item flags decide.
                body = {"flags": {"extension_attributes": {"tkg_all_do_not_replace": 0}, "items": entries}}
                self._api("POST", "/api/ext/tkg-sales/cart/update-flags", cart=cart, body=body)
        result = self.cart()
        result.warnings = warnings + result.warnings
        return result

    def cart(self):
        cart = self.state.get("cart")
        if not cart:
            return Cart(store=self.id)
        lines = self._pull(cart)
        if lines is None:
            return Cart(store=self.id, warnings=["Selver had dropped the previous cart"])
        if not lines:
            return Cart(store=self.id, cart_id=cart)
        self._user_token()   # refresh (if due) once, before the parallel calls below
        with ThreadPoolExecutor(max_workers=2) as pool:
            totals_f = pool.submit(self._api, "GET", "/api/cart/totals", cart=cart)
            flags_f = pool.submit(self._api, "GET", "/api/ext/tkg-sales/cart/get-flags", cart=cart)
            totals, flags = totals_f.result(), flags_f.result()
        row = {t["item_id"]: t for t in totals.get("items") or []}
        no_replace = {f["item_id"]: (f.get("extension_attributes") or {}).get("tkg_do_not_replace") for f in flags.get("items") or []}
        out = []
        for l in lines:
            t = row.get(l["item_id"], {})
            flag = no_replace.get(l["item_id"], (l.get("extension_attributes") or {}).get("tkg_do_not_replace"))
            out.append(CartLine(id=l["sku"], name=l.get("name"), qty=float(l["qty"]), price=t.get("price_incl_tax"),
                                total=t.get("row_total_incl_tax"), replace=None if flag is None else not flag,
                                line_id=str(l["item_id"])))
        segments = {s["code"]: s.get("value") for s in totals.get("total_segments") or []}
        fees = {k: segments[k] for k in ("packaging", "shipping") if segments.get(k)}
        ext = flags.get("extension_attributes") or {}
        return Cart(store=self.id, lines=out, subtotal=totals.get("subtotal_incl_tax"), fees=fees,
                    total=totals.get("grand_total"), replace_all=not ext.get("tkg_all_do_not_replace") if ext else None,
                    cart_id=cart, url=f"{BASE}/cart")

    def cart_clear(self):
        cart = self.state.get("cart")
        if cart:
            self._api("POST", "/api/ext/tkg-sales/cart/truncate", cart=cart, body={}, allow_error=True)
        return self.cart()

    def cart_share(self):
        cart = self.state.get("cart")
        if not cart:
            raise StoreError("Selver: the cart is empty; add items first")
        code = self._api("POST", "/api/ext/tkg-sales/share-cart/generate", body={"guestMaskedCartId": cart},
                         params={"token": "", "storeCode": "et"})
        return f"{BASE}/cart/restore-share/{code}"

    # -- delivery ---------------------------------------------------------------

    def _shipping_methods(self, address: dict | None = None) -> list[dict]:
        cart = self.state.get("cart") or self._new_cart()
        body = {"address": {"country_id": "EE", **(address or {})}}
        return self._api("POST", "/api/cart/shipping-methods", cart=cart, body=body) or []

    def locations(self):
        out = []
        for m in self._shipping_methods():
            title = strip_tags(m.get("method_title")) or ""
            ext = m.get("extension_attributes") or {}
            if not title.startswith("Tulen"):
                continue
            street = ", ".join(s for s in ext.get("street") or [] if s)
            # "Tulen Anne Selveri infoletti järele (TARTU)" -> "Anne Selver"
            name = re.sub(r"^Tulen\s+|\s+järele.*$", "", title).replace("infoletti", "").replace("'i", "")
            name = re.sub(r"\bSelveri\b", "Selver", re.sub(r"\s+", " ", name)).strip()
            address = ", ".join(x for x in [street.split(", ")[-1] if street else None,
                                            " ".join(x for x in [ext.get("postcode"), ext.get("city")] if x)] if x)
            out.append(Location(id=m["method_code"].split("_")[-1], name=name, kind="pickup", address=address or None,
                                price=ext.get("min_price")))
        return out

    def _courier_methods(self) -> list[dict]:
        if self._user_token():                      # logged in: the address saved on the account
            a = self._shipping_address()
            address = {"postcode": a.get("postcode"), "city": a.get("city"), "street": a.get("street")}
        else:
            p = self.config.profile()
            address = {"postcode": p.postcode, "city": p.city, "street": [p.address.split(",")[0]] if p.address else None}
        address = {k: v for k, v in address.items() if v}
        if "postcode" not in address:
            raise StoreError("Selver: log in, or set DELIVERY_ADDRESS (with postcode) in .env, to list courier slots")
        return [m for m in self._shipping_methods(address)
                if m.get("carrier_code") == "timeslotshipping" and not (strip_tags(m.get("method_title")) or "").startswith("Tulen")]

    def _delivery_methods(self) -> list[tuple[str, str]]:
        """(method id, label): the pickup point from SELVER_PICKUP_POINT, else courier to the address."""
        pickup = self.config.get("SELVER_PICKUP_POINT")
        if pickup:
            names = {l.id: l.name for l in self.locations()}
            if pickup not in names:
                raise StoreError(f"Selver: unknown pickup point {pickup}; see `groceries locations selver`")
            return [(pickup, f"pickup: {names[pickup]}")]
        return [(m["method_code"].split("_")[-1], strip_tags(m.get("method_title"))) for m in self._courier_methods()]

    def slots(self, date=None):
        out = []
        cart = self.state.get("cart") or self._new_cart()
        for method_id, label in self._delivery_methods():
            data = self._api("GET", f"/api/ext/timeslot/get-method-data/{method_id}/0", cart=cart)
            for s in data.get("slots") or []:
                if not s.get("enabled") or (date and s["date"] != date):
                    continue
                start, end = _slot_times(s["date"], s["time"])
                out.append(Slot(id=f"{method_id}:{s['id']}:{s['date']}", start=start, end=end,
                                price=parse_number(s.get("label")), method=label))
        return out

    def reserve(self, slot_id):
        try:
            method_id, timeslot_id, date = slot_id.split(":")
        except ValueError:
            raise StoreError(f"Selver: bad slot id '{slot_id}', expected method:slot:date from `slots`") from None
        cart = self.state.get("cart") or self._new_cart()
        result = self._api("POST", "/api/ext/timeslot/reserve", cart=cart, body={"timeslotId": int(timeslot_id), "date": date})
        if not (isinstance(result, dict) and result.get("success")):
            raise StoreError(f"Selver: could not reserve slot {slot_id}: {result}")
        held = (self._api("GET", "/api/ext/timeslot/get-reservation", cart=cart, allow_error=True) or {})
        res = held.get("reservation") if isinstance(held, dict) else None
        res = res or {}
        expires = res.get("expired_at")
        self.state.update(slot=slot_id)
        to_iso = lambda t: t.replace(" ", "T")[:16] if t else None
        return Reservation(id=str(res.get("timeslot_id") or timeslot_id), slot_id=slot_id,
                           expires_at=datetime.fromtimestamp(int(expires), timezone.utc).isoformat() if expires else None,
                           start=to_iso(res.get("reserved_time_from")), end=to_iso(res.get("reserved_time_to")))

    # -- account: favorites and orders --------------------------------------------

    def _wishlist(self) -> dict:
        self.require_login()
        data = self._api("GET", "/api/ext/vsf-api-multi-wishlist/wishlists", params={"token": self._user_token()})
        lists = (data or {}).get("wishlists") or []
        if not lists:
            raise StoreError("Selver: no favorites list on this account yet")
        return lists[0]

    def favorites(self):
        wishlist = self._wishlist()
        entries = [(e.get("product") or {}) for e in wishlist.get("products") or []]
        skus = [e.get("sku") for e in entries if e.get("sku")]
        found = {p.id: p for p in self.products(skus)} if skus else {}
        return [found.get(e["sku"]) or Product(store=self.id, id=e["sku"], name=e.get("name") or e["sku"], in_stock=False)
                for e in entries if e.get("sku")]

    def canonical_ids(self, ids):
        """EANs (all digits) -> Selver SKUs, in one catalogue request; SKUs pass through."""
        eans = [i for i in ids if i.isdigit()]
        found = {p.ean: p.id for p in self.products(eans) if p.ean} if eans else {}
        return {i: found.get(i, i) for i in ids}

    def _sku(self, product_id: str) -> str:
        return self.product(product_id).id if product_id.isdigit() else product_id

    def favorite_add(self, product_id):
        wishlist = self._wishlist()
        sku = self._sku(product_id)
        self._api("POST", "/api/ext/vsf-api-multi-wishlist/wishlists/products/add", params={"token": self._user_token()},
                  body={"wishlistId": wishlist["id"], "wishlistItems": [{"sku": sku, "quantity": 1}]})
        return {"store": self.id, "added": sku}

    def favorite_remove(self, product_id):
        wishlist = self._wishlist()
        sku = self._sku(product_id)
        item = next((e for e in wishlist.get("products") or [] if (e.get("product") or {}).get("sku") == sku), None)
        if item is None:
            raise StoreError(f"Selver: {sku} is not in favorites")
        self._api("POST", "/api/ext/vsf-api-multi-wishlist/wishlists/products/remove", params={"token": self._user_token()},
                  body={"wishlistId": int(wishlist["id"]), "wishlistItemsId": [item["id"]]})
        return {"store": self.id, "removed": sku}

    @staticmethod
    def _to_order(o: dict) -> Order:
        lines = [OrderLine(id=i.get("sku"), name=i.get("name"), qty=float(i.get("qty_ordered") or 0),
                           price=i.get("price_incl_tax"), total=i.get("row_total_incl_tax"))
                 for i in o.get("items") or [] if not i.get("parent_item_id")]
        return Order(store="selver", id=str(o.get("entity_id")), number=o.get("increment_id"), status=o.get("status"),
                     created=o.get("created_at"), total=o.get("grand_total"), lines=lines)

    def orders(self, limit=10):
        self.require_login()
        data = self._api("GET", "/api/user/order-history",
                         params={"token": self._user_token(), "pageSize": limit, "currentPage": 1})
        return [self._to_order(o) for o in (data or {}).get("items") or []]

    def order(self, order_id):
        for o in self.orders(50):
            if order_id in (o.id, o.number):
                return o
        raise StoreError(f"Selver: order {order_id} not found in the last 50 orders")

    # -- checkout ---------------------------------------------------------------

    def _shipping_address(self) -> dict:
        me = self._me()
        addresses = me.get("addresses") or []
        default = next((a for a in addresses if str(a.get("id")) == str(me.get("default_shipping"))), addresses[0] if addresses else None)
        p = self.config.profile()
        if default:
            street = list(default.get("street") or []) + [""] * 2
            return {"region": (default.get("region") or {}).get("region", ""), "region_id": default.get("region_id") or 0,
                    "country_id": default.get("country_id") or "EE", "street": street[:2], "company": "",
                    "telephone": default.get("telephone") or p.phone or "", "postcode": default.get("postcode"),
                    "city": default.get("city"), "firstname": default.get("firstname") or me.get("firstname"),
                    "lastname": default.get("lastname") or me.get("lastname"), "email": me.get("email") or p.email,
                    "region_code": ""}
        if not (p.address and p.postcode):
            raise StoreError("Selver: no saved address on the account and no DELIVERY_ADDRESS in .env")
        return {"region": "", "region_id": 0, "country_id": "EE", "street": [p.address.split(",")[0], p.apartment or ""],
                "company": "", "telephone": p.phone or "", "postcode": p.postcode, "city": p.city or "Tallinn",
                "firstname": p.first_name or me.get("firstname"), "lastname": p.last_name or me.get("lastname"),
                "email": p.email or me.get("email"), "region_code": ""}

    def place_order(self, items, slot_id=None, payment=None, dry_run=False, **options):
        """Everything up to payment goes over the API; paying (bank link or card) happens in the browser."""
        self.require_login()
        slot_id = slot_id or self.state.get("slot")
        if not slot_id:
            raise StoreError("Selver: pick a delivery slot first (`groceries slots selver`, then pass --slot)")
        method_id, timeslot_id, date = slot_id.split(":")
        comment = self.config.get("DRIVER_INFO")
        if dry_run:
            return {"dry_run": True, "store": self.id, "items": format_items(items), "slot": slot_id,
                    "would": ["replace the cart with these items and their substitution flags",
                              f"set the courier note to {comment!r}" if comment else "no courier note (DRIVER_INFO unset)",
                              f"reserve slot {slot_id}", "send the delivery address and method",
                              "hand over to the browser for payment"]}
        cart = self.cart_replace(items)
        cart_id = self.state.get("cart")
        flags = {"tkg_all_do_not_replace": 0}
        if comment:
            flags["vaimo_order_comment"] = comment
        self._api("POST", "/api/ext/tkg-sales/cart/update-flags", cart=cart_id, body={"flags": {"extension_attributes": flags}})
        reservation = self.reserve(slot_id)
        address = self._shipping_address()
        self._api("POST", "/api/cart/shipping-information", cart=cart_id, body={"addressInformation": {
            "shippingAddress": address, "billingAddress": address,
            "shipping_method_code": f"timeslotshipping_{method_id}", "shipping_carrier_code": "timeslotshipping"}})
        step = BrowserStep(why="Payment (bank link or card) needs the user. Open the checkout: the cart, slot, address "
                               "and courier note are already set; the user picks a payment method and pays.",
                           url=f"{BASE}/checkout", next="groceries orders selver list")
        return {"store": self.id, "cart": cart.to_dict(), "reservation": reservation.to_dict(), "payment": step.to_dict()}

    def cards(self):
        cart = self.state.get("cart") or self._new_cart()
        methods = self._api("GET", "/api/cart/payment-methods", cart=cart) or []
        return [Card(id=m["code"], label=m.get("title") or m["code"]) for m in methods]

    def pay(self, order_id, card_id=None):
        return BrowserStep(why="Selver payments go through MakeCommerce (bank link or card) in the browser.",
                           url=f"{BASE}/checkout")

# Plan: Estonian multi-store grocery plugin

Status, 2026-11-25 (evening): built as `ee-groceries` v3.0.0, a Python CLI over all three stores with
150+ unit tests against recorded responses, plus `groceries selftest` against the live sites. The
design below was kept, except that one CLI with store adapters replaced per-store bash scripts.

| Capability | Selver | Barbora | Rimi |
|---|---|---|---|
| search / product / nutrition / images / categories | live-verified | live-verified | live-verified (HTML → JSON layer) |
| cart + substitution flags | live-verified (guest) | live-verified (guest pricing) | live-verified (guest) |
| compare across stores | live-verified | live-verified | live-verified |
| login → session import | built, verifying | built | built |
| slots / reserve | slots live-verified (guest), reserve from JS | from real logged-in shapes | not yet (picked at checkout) |
| order | API up to payment, then browser | card on delivery fully API; else browser | browser checkout |
| favorites | from real shapes | from real shapes | from JS + observed |
| order history | Magento shape (no orders yet) | from real shape (no orders yet) | not yet (no orders to learn from) |
| edit placed order | not yet | not yet (order additions exist) | not yet (amendments exist) |

Remaining: Rimi slots over the API, editing placed orders, Rimi order history, and moving the last
payment step to the API where a store allows it. All of these need a real (small, supervised) order.

Original plan follows.

## Why

Prisma closed its e-shop on 1 Aug 2026 (Wolt orders ended 31 Aug) after Coop bought SOK's Prisma Peremarket and its 13 Estonian stores. The ePrisma platform is an S Group internal system and was not part of the deal. `graphql-api.prismamarket.ee` no longer resolves (checked 2026-11-25), so every Prisma script is dead.

Coop has no e-shop of its own: Tallinn, Tartu and Pärnu sell through Wolt and Bolt Food (coop.ee/coopi-e-poed). Only Haapsalu runs its own WooCommerce shop.

## Goal

A tool good enough for the family's weekly shop, built the way the Prisma one was:

- calls the stores' own APIs with curl, no browser except for login and the bank/3DS step
- product data rich enough to choose well: nutrition and macros, ingredients, allergens, origin, pictures, unit prices
- a real end-to-end order: cart, per-item substitution, delivery slot, order, payment, edit, history
- one product format across stores, so stores can be compared and swapped

## Shop feasibility (probed with curl, 2026-11-25)

| | Selver | Barbora (Maxima) | Rimi | Coop |
|---|---|---|---|---|
| Search | Klevu v2 `POST eucs3v2.ksearchnet.com/cs/v2/search` (public key `klevu-14410928010151845`) | `GET barbora.ee/api/eshop/v1/search?query=` JSON, no auth | Server-rendered HTML `/epood/ee/otsing?query=` (`data-gtm-eec-product` JSON per card) | none |
| Product detail | Vue Storefront ES `/api/catalog/vue_storefront_catalog_et/product/_search`: EAN, `product_nutr_*`, `product_ingrediens`, allergens, origin, brand, `unit_price`, `product_weight_step` | Search JSON has price, loyalty promo, `units[].step`, unit price, category, status; no EAN or nutrition (product page renders on the client; endpoint still to find) | Product page HTML has nutrition table | — |
| Images | `/img/800/800/resize/<image>` JPEG | `cdn.barbora.ee/products/<uuid>_m.png` | Cloudinary `MAT_<id>_PCE_EE` | — |
| Stock | `GET /api/stock/list?skus=A,B` (literal commas) | `status` in search | "Ei ole saadaval" in HTML | — |
| Cart | Guest server cart `/api/cart/{create,update,pull,totals,delete}`, works with curl | `/api/eshop/v1/cart/*`, needs login cookie | `PUT /epood/cart/change` + XSRF + session cookie: works with a curl cookie jar | — |
| Checkout API | `/api/cart/shipping-methods` (answers on a guest cart), `/api/ext/timeslot/{is-postcode-valid,get-method-data,reserve,get-reservation}`, `/api/cart/shipping-information`, `/api/cart/payment-methods`, `/api/order`, MakeCommerce `/api/ext/makecommerce/createOrderTransaction` | to discover | to discover | — |
| Substitution | `/api/ext/tkg-sales/cart/{get,update}-flags`: per-item `items`, cart-wide `tkg_all_do_not_replace`, `packaging_type`, paper bag | to discover | to discover | — |
| Account | `/api/user/{me,refresh,order-history}`, wishlists, Partnerkaart OAuth login (`/partnerkaart-auth/callback/:user_token/...`) | login method to discover | to discover | — |
| Fit | Excellent: closest to Prisma | Good for search; cart and checkout unknown | Scraping only | Out |

Fees and minimums, as selver-mcp found them in Oct 2026: Selver bag fee 0.50 €, Barbora 4 € under 39.99 €, Rimi minimum order 20 €.

## Prior art and what to take from it

| | Ours (prisma-market 2.4) | martparve/selver-mcp 0.3 | vootelerotov/claude-plugins 0.4 |
|---|---|---|---|
| Form | Claude Code skill, bash + curl + python3 | Node/TypeScript MCP server (~2.9k LOC, vitest with fixtures) plus chrome-devtools-mcp | Claude Code skill, 4 bash scripts (~100 LOC) |
| Stores | Prisma | Selver, Rimi, Barbora | Selver |
| Search | GraphQL | Selver: Klevu + ES hydration + live stock; Rimi: HTML parse; Barbora: `window.b_productList` in HTML (looks stale: `/otsing` now redirects to `/search` and the page no longer carries the list) | Klevu v1 `n-search` |
| Nutrition | yes, plus ingredients and origin | Selver only (6 macros) | no |
| Images | downloads and shows them | no | URL only |
| Categories | tree traversal | no | no |
| Cart | API | Selver server-side; Rimi/Barbora by JS run inside a Chrome tab | Selver guest cart |
| Checkout | API: slots, reserve, order, edit, pay (Playwright for 3DS) | none: hands the cart to Chrome for login and payment | share link, then the browser |
| Favorites, history | yes | no | no |
| Cross-store compare | — | `compare_prices` | — |
| Weight goods | — | snaps qty to `qty_step` | — |

Take from selver-mcp: the Selver gotchas it verified (stock lookup fails whole if one SKU is unknown; `cart/update` without `item_id` adds, with it sets; `pull` prices exclude VAT, use `totals`; weight step is a string like `"0.30"` and a wrong multiple fails with "Toote samm on muutunud"), the store-neutral product record, quantity snapping, polite HTTP (per-host throttle, backoff, bot-challenge detection), list pricing across stores.

Take from vootelerotov: the Selver share-cart link (`/api/ext/tkg-sales/share-cart/generate` → `/cart/restore-share/<hash>`) as a no-login handoff to the browser.

Keep ours: no MCP server, no Node build, no browser for normal work, a full API checkout.

## Design

```
.claude-plugin/marketplace.json        renamed: ee-groceries
ee-groceries/
  .claude-plugin/plugin.json
  lib/
    http.sh        headers, retry with backoff, challenge detection
    product.py     common product record + nutrition parsing
    env.sh         .env loader (shared + per-store keys)
  skills/
    groceries/     cross-store: compare, weekly staples list, which store
    selver/        SKILL.md + scripts/selver-*.sh
    barbora/       SKILL.md + scripts/barbora-*.sh
    rimi/          SKILL.md + scripts/rimi-*.sh
```

Common product record (every `*-search.sh` / `*-product.sh` emits it, JSON-pipeline friendly like the Prisma scripts):

```
store, id, ean, name, brand, price, regularPrice, discountPct, loyaltyOnly,
unitPrice, unit, packSize, soldByWeight, qtyStep, minQty, inStock,
category, image, url,
nutrition {per, kcal, protein, carbs, fat, sugar, salt}, ingredients, allergens, origin
```

`.env`: shared `DELIVERY_ADDRESS`, `POSTCODE`, `APARTMENT`, `FIRST_NAME`, `LAST_NAME`, `PHONE`, `EMAIL`, `DRIVER_INFO` (migrated from `PRISMA_*`), plus per-store `SELVER_TOKEN`, `SELVER_REFRESH_TOKEN`, `SELVER_CART`, and so on.

Prisma: left out of the new plugin; it stays in git history (tag `v2.4.0`).

## Phases

1. **Selver, read.** `selver-search` (Klevu ranking, ES details, live stock, sort by price or unit price), `selver-product` (nutrition, ingredients, allergens, origin), `selver-image` (JPEG, no `dwebp`), `selver-categories` / `selver-category`. A read-only live smoke script.
2. **Selver, cart.** Guest cart create / set / remove / view / totals with weight-step snapping, per-item and cart-wide no-substitute flags, bag type, share link to finish in the browser. First usable weekly order.
3. **Selver, account and API checkout.** Partnerkaart login once through Playwright, token and refresh in `.env`; postcode check, shipping methods, timeslots and reservation, shipping information, payment methods, place order, pay through MakeCommerce (bank link or card, Playwright), order history, reorder, wishlists as favorites. Needs one logged-in session together to capture the payloads, as with Prisma.
4. **Weekly shop** (`groceries` skill, store-neutral): a family staples file with the preferred product per store, "same as last week", basket macro and price totals, default substitution policy.
5. **Barbora.** Search, product and images from the JSON API; find the nutrition endpoint; login, cart, slots and order after a discovery session.
6. **Compare across stores.** Fan-out search, match on EAN where present, otherwise name plus pack size, rank by unit price, add fees and minimums.
7. **Rimi.** HTML search and product parsing, cart through a curl cookie jar, checkout after discovery.

Out of scope: Coop and Wolt/Bolt Market (no own API, app-style auth), Lidl (no e-shop).

## Open questions

- Which store delivers to the family's address and is the one you would pick? Selver is assumed first.
- Is there a Partnerkaart (Selver) account to log in with?
- OK to rename the plugin (reinstall needed)?

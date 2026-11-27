# Rimi Estonia e-pood (rimi.ee/epood): API reference

Discovery notes for a curl/urllib adapter. Probed 2026-11-25 (site revision `6.23.2-d224d93c`).

Tags:

- **VERIFIED-CURL**: called from a plain curl cookie jar, response captured (fixture named).
- **OBSERVED-IN-BROWSER**: seen in Chrome network traffic or page DOM; not replayed with curl.
- **FROM-JS**: read from the site's JS bundles or server-rendered HTML only; never called.

Fixtures live in `tests/fixtures/rimi/`. Cart UUIDs, `_token` values, CSP nonces and the Maps key are replaced with placeholders.

## Platform in one paragraph

Laravel storefront behind CloudFront, jQuery plus Vue islands, with SAP Commerce (Hybris) behind it (the `query` grammar `text:sort:facet:value` and the `SH-x-y-z` category codes give it away). Almost everything returns **server-rendered HTML**, often wrapped in JSON when the request carries `X-Requested-With: XMLHttpRequest` and `Accept: application/json`. No product JSON API exists; parse HTML. Route names come from an inline `Storefront = { routes: {...} }` script on every page, plus `CART_CONFIG` and `SOCIAL_CARD_CONFIG`. A few account pages under `/epood/ee/Profiil/...` are Inertia/Vue (see "Account").

## Common request rules

| Rule | Detail |
|---|---|
| Headers | Desktop Chrome `User-Agent`, `Accept-Language: et-EE`. AJAX calls: `Accept: application/json`, `X-Requested-With: XMLHttpRequest`. |
| Session | Cookies `rimi_storefront_session` (httpOnly) and `XSRF-TOKEN` (readable by JS), both on `www.rimi.ee`, both 21 days. JS can only see `XSRF-TOKEN`, including when logged in. Any other httpOnly cookies set at login are unknown. |
| CSRF | Every non-GET call needs `X-XSRF-TOKEN: <url-decoded XSRF-TOKEN cookie>`. Without it you get **HTTP 419** `{"message":"CSRF token mismatch."}` (`cart-csrf-mismatch.json`). Server-rendered forms also carry a plain `_token` field (the same session token). |
| Bootstrap | **`GET /epood/api/v1/csrf-token` → 204** and sets both cookies (VERIFIED-CURL). Don't bootstrap from `/epood/ee`: CloudFront caches it (`cache-control: public, max-age=1800`, `x-cache: Hit`) and it sets no cookies. Any `no-cache` page such as `/epood/ee/otsing` also works. |
| Non-AJAX writes | Leave out `X-Requested-With` and Laravel answers a write with a 302 redirect to `/epood/ee/checkout`, even though the change was applied. Always send it, and don't follow redirects on writes. |
| Rate | About 150 requests at 1/s over the session: no 429, no challenge page, no bot cookie. The only CAPTCHA is reCAPTCHA v3 on the social card, top-up and registration, plus reCAPTCHA Enterprise on SSO login. |
| Locale | `ee` path segment (`/epood/ee/...`), `?locale=ee` on `/api/v1/*`. `ru` and `en` exist too. |

## 1. Search: VERIFIED-CURL

### Full page
`GET /epood/ee/otsing?query=<q>&currentPage=<n>&pageSize=<20|40|60|80>`. `page=` is ignored; the parameter is `currentPage`, 1-based. The full page is about 650 KB for 53 cards. Fixture: `search-kodujuust.html`.

### JSON-wrapped (use this)
Same URL with AJAX headers. Returns JSON whose values are HTML fragments (about 180 KB for 20 cards, `search-kodujuust-xhr.json`):

| Key | Content |
|---|---|
| `products` | `<ul class="product-grid">` with `<li class="product-grid__item">` cards |
| `pagination` | `<nav class="pagination">`; links carry `data-page="N"`. Stop when a page has fewer cards than `pageSize`; a page past the end returns 0 cards. |
| `sort`, `pageSize`, `selectedPageSize` | dropdown HTML, effective page size |
| `facets`, `mobileFacets`, `categoryFilter` | facet HTML; each checkbox `value` is a complete `query` string to send back |
| `searchUrl` | canonical URL of this result |

`pageSize` is capped at **100**: a request for 200 returns `selectedPageSize: 100`.

### Query grammar (Hybris)
`query=<text>:<sort>:<facetKey>:<value>[:<facetKey>:<value>...]`, URL-encoded.

- Sorts: `relevance` (Populaarseimad), `price-asc`, `price-desc`, `priceunit-asc` (cheapest unit price first), `priceunit-desc`.
- The UI always adds `assortmentStatus:inAssortment`. With or without it, `kodujuust` returned the same 53 cards, including one "Ei ole saadaval" card.
- Facets seen: `brand:Alma`, `categoryNamePath:...`, `allCategories:SH-11-4-20`, `fixedPrice:true`, `diet:Laktoosivaba`, `countryOfOrigin:Eesti`, `milkFat:5%25`, `certificates:...`.
- Text can be empty: `:relevance:brand:Alma:assortmentStatus:inAssortment`.
- **Lookup by id works**: `query=965285` returns exactly that product.

### Card fields (selectors inside `.js-product-container`)

| Field | Source |
|---|---|
| id | `data-product-code`, or `id` in `data-gtm-eec-product` |
| name | `.card__name`, or `name` in the gtm JSON |
| category code | gtm JSON `category`, e.g. `SH-11-4-20` (product page and cart give the full path `SH-11-4-20/SH-11-4/SH-11/SH`) |
| brand | gtm `brand` is **always null in search**; product page and cart fill it in |
| price | `.card__price .sr-only` → `"2.49 € per tk"` (dot decimal, unit after `per`). Or `<span aria-hidden>2</span><sup>49</sup><sub>€/tk</sub>`. |
| gtm `price` | **Don't use it as the unit price.** For weight goods it is price/kg × default step: banana 1.29 €/kg, step 0.7 → `0.9`; 815841 at 5.69 €/kg, step 1.2 → `6.83`. |
| old price / discount | `.card__price-wrapper.-has-discount` plus `.card__old-price .sr-only` → `"Tavahind: 2,19 €"` (comma decimal) |
| loyalty price (Rimi kaart) | `.price-label` inside the image wrapper, with `img[src*="promotion-labels/rimi-card"]`, `.price-label__price .major` / `.cents`, and `.price-per-unit` → `"4,29 €/kg"` |
| unit price | `.card__price-per .sr-only` → `"Hind ühiku kohta: 4,98 €/kg"` (comma decimal; units seen: kg, l, tk) |
| unavailable | the price wrapper holds only `<p class="card__price-per">Ei ole saadaval</p>`, with no cart forms and a `button.card__similar-btn[data-href="/epood/ee/otsing/similar?category=SH-6-1-2"]` |
| url | `a.card__url[href]` → `/epood/ee/tooted/<cat path>/<slug>/p/<id>` |
| image | `img[data-src]` → `https://rimibaltic-res.cloudinary.com/image/upload/<transform>/d_ecommerce:backend-fallback.png/MAT_<id>_PCE_EE` (`_KGM_EE` for goods sold by kg). Swap the transform for size, e.g. `b_white,c_fit,f_webp,h_960,q_auto,w_960`. |
| sale unit, step, min, max | `form.js-counter`: `input[name=step]` and `input[name=amount]` with `min`, `max` (100), `data-unit` (`tk` or `kg`), `data-big-order-quantity`. Piece goods: step 1, min 1. Banana 270939: step 0.7, min 0.7, unit kg. |
| approx. piece weight | `p.card__message.js-approximate-count[data-step="0.15"]` (kg per piece, for weight goods) |
| badges | `.type-badge button[data-title]`, e.g. "Valmistatud Eestis", "Hea hind iga päev" |
| pack size | not a separate field; parse it from the name (`500g`, `kg`, `8x100g`) or take `Kogus` from the product page |

### Suggestions (typeahead): VERIFIED-CURL (partly)
- `GET /epood/api/v1/search/suggestions/products?query=<q>` → `{productsHtml, hasResults, searchUrl}` (the same card markup).
- `.../suggestions/keywords` answered 422 "locale required"; `.../suggestions/categories` answered 500. Add `&locale=ee` (untested).

## 2. Product page: VERIFIED-CURL

`GET /epood/ee/tooted/<anything>/p/<id>` → **301** to the canonical URL. `/epood/ee/tooted/p/<id>` and `/epood/ee/tooted/x/p/<id>` both work, so **fetch by id alone works**. `/epood/ee/p/<id>` is 404. Each page is about 150 KB. Fixtures: `product-965285.html` (dairy, full data), `product-171334.html` (chocolate; allergens in capitals), `product-270939.html` (banana, sold by kg; no nutrition).

Embedded data:

1. **JSON-LD** `<script type="application/ld+json">`: `Product` with `name`, `image[]`, `description`, `sku`, `offers.price`, `offers.availability` (`InStock`), `priceCurrency`. The most robust source for name, price and availability.
2. **`Storefront.product_details_page.tabs[0].html`**: a JS string literal in an inline script (JSON-compatible, `"`-escaped). Extract it with the regex `identifier: 'details',.*?html: (".*?"),\n` and `json.loads`. It holds:
   - `dl.list > .item > dt/dd`: `Päritolumaa` (origin), `Kaubamärk` (brand), `Tootja` (manufacturer), `Kogus` (e.g. `0.5 kg`, the pack size)
   - `h3.heading` "Toote andmed" (description), "Koostisosad" (ingredients; allergens in CAPITALS, no separate allergen list seen), "Lisainfo" (storage temperatures), "Toitumisalane teave" (`Kogus 100 g/ml kohta`), "Tootja kontakt"
   - `.product__table table`: rows `energiasisaldus` → `456 kJ/ 109 kcal`, `rasvad`, `millest küllastunud rasvhapped` (`td.indent`), `süsivesikud`, `millest suhkrud`, `valgud`, `sool`, all in `g`, per 100 g/ml
   - a full product card (same markup as search; there the gtm JSON has `brand` and the full category path)
3. `data-gallery` on `div[data-product-gallery]` (HTML-escaped JSON): `[{thumb, main, zoom, alt}]`, every image.
4. Breadcrumb `nav[aria-label="Breadcrumb navigation"] a` → category links `/epood/ee/tooted/.../c/SH-11-4-20`.
5. `.other-from-brand a` → brand search link.

No EAN or GTIN anywhere in the HTML, the JSON-LD or the gtm data. Fresh produce (the banana) has origin and description but no nutrition table.

Lazy tabs (FROM-JS, not called): `/epood/ee/tooted/<id>/recommendations`, `/epood/ee/tooted/<id>/recipes`.

## 3. Categories: VERIFIED-CURL

- **Tree**: `GET /epood/api/v1/content/category-tree?locale=ee` → `{categories:[{name,url,iconUrl,iconFont,descendants:[...]}], menuItems:[...]}`. 19 top-level categories, 772 nodes, 3 levels deep. Codes are the last URL segment (`/c/SH-11-4-20`). Fixture: `categories.json` (level 3 cut for 8 of 19 top categories to stay under 80 KB).
- **Listing**: `GET /epood/ee/tooted/<any-slug>/c/<code>?currentPage=N&pageSize=N&query=:<sort>:allCategories:<code>:assortmentStatus:inAssortment` with AJAX headers returns the same JSON shape as search (`category-SH-11-4-20-xhr.json`). The slug can be anything (`x`) when you use AJAX headers.
- Alternative: search with `query=:relevance:allCategories:<code>:assortmentStatus:inAssortment` (same 23 cards for SH-11-4-20).
- Full-page category HTML uses `pageSize=40` by default; its pagination links carry only `currentPage`.

## 4. Cart: VERIFIED-CURL (guest, plain cookie jar)

Bound to the Laravel session. The guest cart gets a UUID (`/epood/users/anonymous/carts/<uuid>/...`); a logged-in cart has a numeric id (`/epood/users/current/carts/<n>/...`, OBSERVED-IN-BROWSER).

| Call | Detail |
|---|---|
| `PUT /epood/cart/change` | JSON `{"_method":"put","product":"<id>","amount":"<qty>"}`. Headers: AJAX headers, `Content-Type: application/json`, `X-XSRF-TOKEN`. The browser also sends `X-Cart-Update-Timestamp: <ms>` and, from the +/- counter, `"step"`. Neither is required. Form-encoded `POST` with `_method=put` also works. **Response is always `200 []`.** |
| set qty | same call; `amount` is the absolute quantity, not a delta |
| remove | leave out `amount` (what the "Eemalda" form sends) or send `"amount":"0"`; both verified |
| weight goods | `amount` in kg (`"1.4"`). Off-step values are **snapped by the server**: 815841 (step 1.2) `1.0` → 1.2 (min), `2.0` → 2.4 |
| limits | `amount` > max is capped to 100; unavailable product (976836) is silently ignored. You learn the outcome only by reading the cart back. |
| `GET /epood/cart/refresh` | applies queued changes; returns `{sideCart, mobileNavigationCart, headerCart, headerCartSummary:{entryCount,totalPrice:"16,11"}, showConfigureDeliveryPopup, isCalculated:false, isDigitalCart}`. Line prices are not filled in yet (`cart-03-refresh.json`). |
| `GET /epood/cart/recalculated` | same keys with `isCalculated:true` and prices filled in. **Read totals from here.** (`cart-04`, `cart-09`, `cart-15`, `cart-23`) |
| `GET /epood/api/v1/cart?locale=ee` | same shape; the read-only "current cart" call (`cart-01-api-cart-empty.json`) |
| `GET /epood/ee/checkout/cart/categories-and-summary` | `{summary, categories, substitution}`: summary has VAT (`Käibemaks`), `Pakkimise tasu`, `Kokku` and the min-order warning (`cart-categories-and-summary.json`) |
| `GET /epood/ee/checkout` (or `/epood/ee/checkout/refresh` → 302 there) | full cart page HTML |

Reading the `sideCart` HTML:

- Lines are `.side-card.js-product-container[data-product-code]`. Their `data-gtm-eec-product` holds `{id,name,category,brand,price,quantity}`. Piece goods have `price` = unit price and `quantity` = count. **Weight goods have `price` = line total, `quantity` = 1 and `metric1` = grams.**
- Line total: `#cart-entry-price-<id>` → `"7.47 €"`. Amount: `form.js-counter input[name=amount]` (`value`, `min`, `max`, `data-unit`).
- Promo gifts are auto-added as `.js-gift-container` (e.g. 1312259 "Kingitus - Ahmad tee", 0.00 €, "Kogust ei saa muuta"). Removing one goes through `/epood/users/anonymous/carts/<uuid>/gifts/<n>/confirm-delete?productCode=<id>` (FROM-HTML). A gift stays after the item that triggered it is removed.
- Summary rows: `.side-cart__summary .row` → `"17,51 € on puudu miinimum tellimuse summast"`, `Pakkimise tasu`, `Kokku`. The `data-order-threshold-state` attribute is `empty`, `pending` or (presumably) reached.

**Minimum order 20.00 €** (2.49 € cart → "17,51 € puudu"). **Packing fee grows with the basket**: 1.19 € on a 44 € order (Nov 2026), 3.99 € on a 268 € cart; 0.00 € below the minimum. Home delivery 4.99 € below 69.99 €; express (55 min) costs 2.99 € extra. Home delivery is free from 69.99 € ("Ostudele alates 69,99€ tasuta (v.a Ekspress tarne)"); store pickup is free. Delivery fee tiers below 69.99 € were not seen (they need a slot; see the "E-poe teenuste hinnakiri" page).

Other cart routes (FROM-JS, `CART_CONFIG`): `PUT /epood/cart/comment {comment}` (max 255), `PUT|DELETE|GET /epood/cart/coupon {couponCode}`, `GET /epood/cart/rewards`, `POST /epood/cart/save`, `/epood/cart/set-active`, `GET /epood/users/{anonymous|current}/carts` (saved carts; logged in → `{carts:[{code,name}]}`, OBSERVED-IN-BROWSER), `GET .../carts/<id>/prices`, `/epood/cart/delete-products/show` (the "Tühjenda ostukorv" modal), `/epood/cart/out-of-stock`.

### Substitution ("Toodete asendamine"): VERIFIED-CURL
- **Per item**: `PATCH /epood/cart/substitute/product`, JSON `{"_method":"patch","product":"<id>","allow":"1"}`. Leave out `allow` to forbid substitution for that item. Response is 200 with an empty body. State: `input#substitutable_<id>.js-substitutable[checked]` in the cart `categories` HTML.
- **Whole cart**: `PUT /epood/cart/substitute/cart?allow=1|0`; response 200 with an empty body. State: `input#substitute_all[checked]`, with class `indeterminate` when items differ.
- Default is allow-all. Before checkout the "Maksma" button (`data-require-substitution-choice`) opens `GET /epood/users/<anonymous|current>/carts/<id>/substitution-choice` (radio `substitution_choice` 1/0). Its submit calls `PUT /epood/cart/substitute/cart {allow}` and then follows the button's `href` (FROM-JS).

## 5. Delivery, pickup, slots

| Call | Status | Detail |
|---|---|---|
| `GET /epood/api/v1/reservation?locale=ee` | VERIFIED-CURL (guest) and OBSERVED-IN-BROWSER (logged in) | `{reservationWizardHtml, reservationMobileHtml, homeDeliveryModalUrl, isDigitalCart}`, the "Vali tarneviis / Vali aeg" bar (`reservation-guest.json`) |
| `GET /epood/ee/checkout/delivery/home/suggest?query=<address>` | VERIFIED-CURL, anonymous | `[{longitude, latitude, name, magic_key}]` (`address-suggest.json`) |
| `POST /epood/ee/checkout/delivery/home/guest/confirm` | FROM-HTML/JS, **not called** | FormData `_token, magic_key, location, apartment, floor, comment`; AJAX headers → JSON with `reserveNext` (slot modal URL) and the new wizard HTML |
| `GET /epood/ee/checkout/reserve/home/user` | OBSERVED-IN-BROWSER (logged in) | modal HTML: `form.js-user-address-form` (POST, `_token`, radio `saved_address=<addressId>`, `comment[<addressId>]`), "Lisa aadress" → `/epood/ee/checkout/delivery/home/address-form` |
| user address confirm | FROM-JS, **not called** | POST the form above (FormData, AJAX headers) → JSON `{reserveNext, reservationWizardHtml, reservationMobileHtml}`; the JS then opens `reserveNext` as the slot modal |
| `GET /epood/ee/checkout/reserve/collect/initialize` → `.../collect/cities` | OBSERVED-IN-BROWSER | pickup city modal |
| `GET /epood/ee/checkout/delivery/collect/cities/edit` | VERIFIED-CURL, anonymous | page listing cities → `/epood/ee/checkout/delivery/collect/stores/edit?city=<name>` |
| `GET /epood/ee/checkout/delivery/collect/stores/edit?city=Tallinn` | VERIFIED-CURL, anonymous | 23 stores: `input[name=store][value=ER21]`, `.location-title`, `.location-subtitle` (address), `.pickup-type` (Väljastuspunkt / Rimi Drive), map `/epood/ee/checkout/delivery/collect/stores/<code>/location` (`collect-stores-tallinn.html`) |
| `POST /epood/ee/checkout/delivery/collect/stores/update` | FROM-HTML/JS, **not called** | form-urlencoded `_token, store=<code>`, `Accept: application/json` → `{reservationNextUrl, modalType, modalUrl, ...}`; `reservationNextUrl` is the slot modal |
| slot modal (`reserveNext` / `reservationNextUrl`) | FROM-JS | modal HTML with `form.js-choose-date-slot` (date radios) and `form.js-choose-time-slot` (`time_id` radios). Changing the date sends `GET <dateForm.action>?<serialized dateForm>` with `X-Requested-With`; the response is the time-slot HTML. |
| `POST /epood/ee/checkout/reserve/time-slots/choose` | FROM-JS, **not called** (reserves a slot) | multipart FormData `time_id`, optional `is_delta_confirmed=1`, plus `products[<code>][code]` and `products[<code>][amount]` for pending cart lines. AJAX headers. Response `{reservationWizardHtml, reservationMobileHtml, modalType, modalUrl (unavailable items), reservationNextUrl (Rimi Drive car-plate step)}`; errors in `errors.time_id[0]` / `errors.message[0]` |
| reservation expiry warning | FROM-HTML | `/epood/ee/checkout/reserve/warning`, `/epood/ee/checkout/reserve/configure-delivery-warning` |
| locker delivery, car plates | FROM-JS | `locker-delivery-modal`, `car-plate-modal` exist; routes not mapped |

**Slots, VERIFIED-CURL (guest, pickup) on 2026-11-25:** `POST /epood/ee/checkout/delivery/collect/stores/update`
form `_token, store=ER21` (AJAX headers) → `{reservationNextUrl:"/epood/ee/checkout/reserve/edit/time-slots", deliveryNextUrl, reservationWizardHtml, reservationMobileHtml}`
(`collect-store-update.json`). `GET` that URL → full modal: `form.js-choose-date-slot` (GET, `date` radios, the shown
date is `checked`) and `form.js-choose-time-slot` (POST `/epood/ee/checkout/reserve/time-slots/choose`, `_token`,
`time_id` radios) (`timeslots-collect-today.html`). `GET …/time-slots?date=YYYY-MM-DD` → just the time list fragment
(`timeslots-collect-2026-11-26.html`). Each row: `.value[data-gtm-click-name="09:00 - 10:00"]` with
`input[name=time_id]` (`disabled` when taken), `.value__availability` ("Ainult 2 aega veel järel!"), `.value__price`
("0,00 €"). Choosing a slot (POST) was not sent in this session; the adapter posts `_token` + `time_id`.

Previously: **Can slots be listed anonymously?** Not settled. As far as the JS shows, the slot modal URL only comes back after a delivery address (guest `magic_key` confirm or saved address) or a pickup store has been posted to the session. That POST was not sent, because it changes session state. Address suggestions and store lists work anonymously. A logged-in user has saved addresses (`saved_address` ids), so the adapter flow is: POST saved address → GET `reserveNext` → parse date/time radios → POST `time-slots/choose`.

## 6. Account (logged-in reads: OBSERVED-IN-BROWSER, values not recorded)

| Call | Detail |
|---|---|
| `GET /epood/api/v1/customer/current?locale=ee` | `{type, id, displayName}` |
| `GET /epood/api/v1/users/current/greeting?locale=ee` | `{userName}` |
| `GET /epood/api/v1/users/current/config?locale=ee` | `{cart_is_created, cart_is_calculated, cart_is_saved, cart_name, is_guest, ...}`. **`is_guest` is the cheap "am I logged in?" check.** |
| `GET /epood/api/v1/navigation/account-menu?locale=ee` | `{menuItems:[{title,url,icon,isInertia,action}]}` |
| `GET /epood/ee/Konto/profiil` | server HTML: favorite pickup store, delivery addresses, Rimi Drive car plates, name/phone/e-mail. Address actions: `POST /epood/ee/Konto/profiil/address` with `_method=patch` + `addressId` + `default` (set default) or `_method=delete` + `addressId`. Address ids are 10 digits. `profile_address_list` route (FROM-JS) returns the list as JSON. |
| `GET /epood/ee/Konto/tellimused` | server HTML "Aktiivsed tellimused" plus "Tellimuste ajalugu" (empty for this account). Per-order forms `.js-open-view-order-modal`, `-cancel-`, `-change-delivery-`, `-add-products-` whose `action` URLs are rendered server-side; the view adds `?timezone=Europe/Tallinn` (FROM-JS) |
| `GET /epood/ee/Profiil/Ostude%20ajalugu` (new Inertia page) | **returned 403** "Ostukärul esines ootamatu viga" for this account |
| order JSON (FROM-JS) | `GET /epood/orders/<id>/details`, `/abilities`, `/status`, `/invoice`, `/credit-note/<code>`; `POST /epood/orders/<id>/reorder`, `/add-products`, `/change-delivery`, `/cancel`; `/epood/pos-transactions/receipts` (store receipts) |
| favorites list | `GET /epood/ee/Konto/minu-lemmikud/personal-products/categories?suggested=0|1&favorites=0|1` → `{categories:[{code,name,itemCount,productsUrl}]}`, then `GET <productsUrl>?suggested=..&favorites=1&is_list_layout=1&currentPage=0` → `{productsHtml, nextPage}` (cards as in search) |
| favorite add/remove (FROM-JS) | `form.js-update-favorite[action="/epood/favorite/product/<id>"]`; **`PUT` to add, `DELETE` to remove** (axios, so XSRF header) |
| saved recipes / carts pages | `/epood/ee/Konto/minu-lemmikud/recipes`, `/epood/ee/Konto/minu-lemmikud/saved-carts` |
| saved payment cards | not found on the profile or cart pages; probably only in the payment step |

## 7. Checkout, order, payment: not mapped

- The cart page "Maksma" button has no `href` while the cart is below 20 €, so the next step URL was not seen. A real ≥20 € cart with a reserved slot is needed to capture the delivery details, payment and confirm steps.
- From CSP and config: payment goes through **EveryPay** (`*.every-pay.eu`, Apple Pay SDK `pay.every-pay.eu/apple_pay/...`) and bank links (SEB, Swedbank, LHV, Coop Pank, Luminor open banking). `register_invoice_payment` is an action name in `ProfileIndex` (business invoices).
- Order amendment: `AMENDMENT_CONFIG {is_amendment, is_confirmable}` on the cart page, and order abilities/change-delivery/add-products endpoints, mean placed orders can be edited.

## 8. Login: OBSERVED-IN-BROWSER (captured in the user's session; values redacted)

- `GET /epood/account/login` → 302 `https://sso.onrimi.net/connect/authorize?client_id=ecom&request_uri=urn:ietf:params:oauth:request_uri:<PAR id>` → 303 `https://sso.onrimi.net/spa/login?ReturnUrl=...`. Duende IdentityServer OIDC with pushed authorization requests; the React SPA sets `.AspNetCore.Session`. Business login: `/epood/account/login?is_business=1`.
- Password: `POST https://sso.onrimi.net/api/account/login` `{username, password, selectedCountry:"ee", selectedPhonePrefix:"", isMobileLogin:false, businessLogin:false}` with header `Recaptcha-Token` (reCAPTCHA **Enterprise**; `handshake` on retry). It may answer `recaptcha_challenge_mail`, meaning a code was e-mailed → `POST /api/account/verify-two-factor {code, rememberDevice:true}` → `POST /api/account/login-after-two-factor` → OIDC redirect back to rimi.ee.
- Smart-ID (FROM-JS): `POST /api/smart-id-login/session-start/personal-code {personalCode, legalEntityId}` (optional `recaptchaToken`), poll `/api/smart-id-login/session-poll/personal-code`, then `POST /api/account/login-smart-id`. Also `/api/smart-id-auth/session-start/{hybrid,user-id}` plus polls, and `/api/smart-id-login/cancel`.
- No Mobile-ID or ID-card login found in the SSO bundle.
- **Plan**: log in in a browser once, then copy the `www.rimi.ee` cookies (`rimi_storefront_session`, `XSRF-TOKEN`, plus any other httpOnly ones set at login) into the jar. Not yet verified with curl. Session lifetime is 21 days (`Max-Age=1814400`) and is probably extended on each request.
- Logout: `/epood/account/logout`.

## Open questions

1. Does a copied logged-in cookie jar work from curl? Check how long it lives, and whether login sets extra httpOnly cookies.
2. Slot listing without a session address (guest), and the exact slot-modal URLs and HTML.
3. Checkout steps after "Maksma": contact and delivery details, payment method list, saved cards, order placement, EveryPay redirect.
4. Order history and details shapes (this account has no orders); the Inertia purchase-history page returned 403.
5. Delivery fee tiers below 69.99 €; express delivery.
6. Whether the server rounds off-step weight amounts to the nearest step or always up (only 2.0 → 2.4 was seen).

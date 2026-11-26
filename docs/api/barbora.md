# Barbora.ee web API reference

Discovery notes for a curl/urllib adapter (no browser at runtime). Captured 2026-11-25 against
barbora.ee build `v2` / buildNumber `3114361489` (React Router/Remix app, assets under
`/barbora-next-build/`).

Evidence labels used below:

| Label | Meaning |
|-------|---------|
| **VERIFIED-CURL** | Called with curl from this machine, response captured (fixture named where saved). |
| **OBSERVED-IN-BROWSER** | Seen as a real XHR/fetch from the barbora.ee page in Chrome (anonymous session). |
| **FROM-JS** | Read from the shipped JS bundles only (generated SDK `react-query.gen-*.js`, route chunks, MSW mock data). Not called. |
| **FROM-REF-REPO** | Claimed by a third-party implementation (github.com/M4tasG/barbora-mcp, github.com/cergfix/barbora-ee-mcp). Not verified here. |

Fixtures: `tests/fixtures/barbora/` (trimmed arrays, field shapes untouched, no cookies or personal data).

---

## 1. Hosts, headers, auth model

### Two equivalent API bases

| Base | Notes |
|------|-------|
| `https://barbora.ee/proxy/api/v1/...` (and `/proxy/api/v2/...`) | What the web app calls (`window.ENV.api.homeUrl + "proxy"`). Auth = cookies (`credentials: include`). The proxy injects the shop tag itself: the `x-target` header can be omitted or any value (tested empty, `EE_MAIN_WEB`, `LT_MAIN_WEB`: identical EE result). **VERIFIED-CURL** |
| `https://production-elb.barbora.ee/api/v1/...` | The backend the proxy forwards to (`window.ENV.api.url`). **Requires `x-target: EE_MAIN_WEB`**, otherwise `400 {"message":"Service tag not found",...}`. Unauthenticated responses carry `www-authenticate: Bearer`. **VERIFIED-CURL** |

`window.ENV.api` on the homepage: `{"url":"https://production-elb.barbora.ee/api/v1/","xTarget":"EE_MAIN_WEB","xSource":"EE_MAIN_WEB","homeUrl":"https://barbora.ee/"}`.
The SDK marks every user endpoint with `security: [{scheme: "bearer", type: "http"}]`, but the browser
never sends an `Authorization` header: the session is an HttpOnly cookie set by `POST /auth/login`.
Use the `/proxy` base plus a cookie jar.

The older `/api/eshop/v1/*` API (mobile-app era) still answers: `GET /api/eshop/v1/search?query=` works
anonymously (**VERIFIED-CURL**, `search-legacy-kodujuust.json`); `GET /api/eshop/v1/cart` returns `401`
anonymously both with and without `Authorization: Basic YXBpa2V5OlNlY3JldEtleQ==` (`apikey:SecretKey`)
(**VERIFIED-CURL**). cergfix/barbora-ee-mcp uses that Basic header plus the session cookie for
`/api/eshop/v1/cart`, `/cart/item?returnCartInfo=true`, `/order/list`, `/order/info?orderid=` and says
`/proxy` rejects the Basic header (**FROM-REF-REPO**). Prefer `/proxy/api/v1`.

### Headers that work (curl)

```
User-Agent: Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36
Accept: application/json
Accept-Language: et-EE,et;q=0.9
Origin: https://barbora.ee
Referer: https://barbora.ee/
Content-Type: application/json        # on POST/PUT/PATCH
```

No API key, CSRF token or fingerprint is needed for any anonymous endpoint listed here.

### Cookies seen

| Cookie | Set by | Purpose |
|--------|--------|---------|
| `AWSALB`, `AWSALBCORS` | every response | AWS ALB stickiness. Harmless; keep in jar. |
| `X-Session-ID` | HTML page responses | Analytics/logging session id (also in `window.ENV.sessionId`). Not needed for API. |
| `X-Fingerprint` | **client JS** (ThumbmarkJS device hash, `thumbmark.esm-*.js`), 1 year, `SameSite=Lax`, not HttpOnly | Read by server-side logging (`handleError`/`log` chunks) and probably forwarded to the backend. cergfix claims a direct HTTP login is blocked without it (**FROM-REF-REPO**, unverified); M4tasG logs in over plain HTTP without it. If login over curl fails, send a stable random 32-hex `X-Fingerprint` cookie. |
| `.BRBAUTH` | `POST /proxy/api/v1/auth/login` | Auth session (name per both reference repos, **FROM-REF-REPO**; not observed because we did not log in). |

### Error shapes (VERIFIED-CURL)

* Unauthenticated: `401 {"message":"Unauthorized","statusCode":401}` (`error-401-unauthorized.json`).
* Validation: `400 {"code":"validationError","title":"errors.eshopApi.ValidationError","detail":"...","validationErrors":[{"field":"limit","error":"limitMustBeInRange","message":"'limit' must be in range between 1 and 200."}],"context":null}` (`error-search-limit-over-200.json`, `error-login-validation.json`).
* Business errors use `{"code": "<camelCaseCode>", ...}`; the JS knows e.g. `invalidCredentials`, `timeslotNotAvailable`, `timeslotNotAvailableForAlcohol`, `addressOutsideOfServiceArea`, `cartSubmitItemOutOfStock`, `userBlocked`, `couponNotFound`, `savedCartAlreadyExists`, `deliveryAddressChangeProductChange`, `timeslotReservationProductChange` (**FROM-JS**).

---

## 2. Rate limiting / bot protection (observed)

* Every API response carries `x-ratelimit-limit: 3000`, `x-ratelimit-remaining`, `x-ratelimit-reset` (seconds left in a 600 s window). That is 3000 requests per 10 minutes per client (IP). **VERIFIED-CURL**
* Cloudflare (`server: cloudflare`, `cf-ray`) sits in front; CDN images on `cdn.barbora.ee` (S3 behind it; unknown paths answer `403 application/xml`).
* About 60 API calls at ~1 req/s plus ~340 static JS downloads at ~4 req/s: no 429, no challenge, no empty 200s.
* cergfix reports a Cloudflare `429 "Just a moment..."` challenge on rapid bursts that clears within a minute (**FROM-REF-REPO**). Keep ~1 req/s, retry on 429 or HTML bodies with backoff.
* No reCAPTCHA/Turnstile on the login page (Chrome, anonymous).

---

## 3. Catalog (all anonymous)

### 3.1 Search: `GET /proxy/api/v1/search/constructor/search` (VERIFIED-CURL, OBSERVED-IN-BROWSER)

Constructor.io-backed search, the one the web UI uses.

| Param | Notes |
|-------|-------|
| `SearchText` | query string |
| `Offset` | 0-based item offset (UI pages by 60) |
| `Limit` | 1..200 (201+ gives `400 limitMustBeInRange`). 200 verified. |
| `Ordering` | one of the response's `orderingOptions`: `brand`, `priceAsc`, `priceDesc`, `comparativePriceAsc` (unit price), `comparativePriceDesc`. Omit for relevance. The UI label map also has `popularity`, `nameAsc`, `nameDesc`, `discountAsc`, `discountDesc` (**FROM-JS**, not offered for search). |
| `BrandFilter` | repeatable (`&BrandFilter=ALMA&BrandFilter=TERE`), ids from `brandFilter[].id` |
| `CountryFilter` | repeatable, ids from `countryFilter[].id` (`EE`, `PL`, ...) |
| `DiscountFilter` | repeatable, `offer`, `regularPrice`, `loyalty` |
| `AttributeFilter` | repeatable, e.g. `lactoseFree` (`attributeFilter[].option`) |

Parameter names are case-insensitive (`searchText=..&limit=3&ordering=priceAsc` works the same, VERIFIED-CURL).

Response (`search-kodujuust.json`, `search-kodujuust-priceAsc.json`, `search-piim-offset60.json`):

```
{ inventories: [Inventory], offset, limit, count,       // count = total hits
  orderingOptions: [...], discountFilter: [...], countryFilter: [{id,value,count}],
  brandFilter: [{id,value,count}], attributeFilter: [{option,count}],
  source: "constructor", resultId, request: {...constructor request echo, sort_by, num_results_per_page...} }
```

`Inventory` (shared by search, category, promotion, recommendation, saved-cart lists):

```
id                "000000000000917431"   (18-digit zero-padded string = SAP matnr)
shopCode          "T032"                 (default shop for anonymous users, GET /config/eshop)
title, brand, url (slug), status ("active" | "outOfStock" | "unavailable" ...)
image             ".../<uuid>_s.png"; imagesOriginal [".../<uuid>.png"]
price             current price for 1 unit (already the loyalty price if promotion.loyaltyCardRequired)
promotion         null | {oldPrice, oldComparativeRateGross, oldComparativeRateNet, percentage,
                          discountType ("loyaltyPrice", ...), id, type ("Discount", ...),
                          loyaltyCardRequired, mixAndMatch, validFrom, validTo}
comparativeUnit   {type: "kg"|"l"|"tk"..., price, priceNet, showNetPrice}   (unit price)
unit              {type: "units"|"kg", min, max, step, initialValue}       (quantity rules for cart)
categoryShortId, categoryPathUrl ("c/2KA9/..."); categoryId is all zeros here, use categoryShortId
productAttributes ["yellowStar", ...], pickingAction, ageLimitation, isAlcohol, inventoryType,
container, expirationDays, popupText, inFavorites
```

Related (VERIFIED-CURL):

* `GET /proxy/api/v1/search/constructor/autocomplete?SearchText=kodujuust&Limit=7` gives `{products:[...light product...]}` (`autocomplete-kodujuust.json`). Fallback in the UI: `/api/v1/search/autocomplete` (same params, **FROM-JS**).
* `GET /proxy/api/v1/search/placeholder?limit=7` returns suggested products for an empty search box.
* Legacy: `GET /api/eshop/v1/search?query=kodujuust` returns `{products:[...], categories, filterOptionsForWeb, sortOptionsForWeb, count, limit, offset, ...}` with snake_case fields (`retail_price`, `comparative_unit_price`, `Url`, `units[]`...) (`search-legacy-kodujuust.json`).

### 3.2 Product detail with nutrition (VERIFIED-CURL, OBSERVED-IN-BROWSER)

* `GET /proxy/api/v1/product/by-url/{slug}`: the product page's own call (seen in Chrome on `/p/kodujuust-alma-5-proc-380-g`).
* `GET /proxy/api/v1/product/{id}` with the 18-digit id returns byte-identical JSON. Use this to fetch by id.

Fixtures: `product-000000000000917431.json`, `product-000000000001200695.json`.

Fields beyond `Inventory`: `images` (`_m.png`), `imagesOriginal`, `description`, `ingredients`,
`allergens`, `foodAdditives`, `alcoholConcentration`, `storageConditions`, `instructionsForUse`,
`package`, `manufacturer`, `supplierContacts`, `countryOfOrigin` (Estonian name, e.g. "Eesti", "Soome"),
`madeInEuropeanUnion`, `madeInHomeCountry`, `netAmount` (g/ml), `extraInfo`, and

```
nutrients: {                       // per 100 g/ml; null when unknown
  calories {value, gdaPercent},   // kcal
  kj {value, gdaPercent},
  protein, carbohydrates, sugar, fat, saturatedFat, salt   // each {value, gdaPercent}
}
```

Gotchas:
* `description` and `ingredients` are HTML-entity encoded (`h&#228;sti`, `R&#213;&#213;SK`); run `html.unescape`.
* `allergens` was `null` on all 4 products sampled; allergens are marked in UPPERCASE inside `ingredients` (EU style: `NISUJAHU`, `KAERAjahu`, "VÕIB SISALDADA SARAPUUPÄHKLEID ...").
* **No EAN/GTIN anywhere** (product, search, legacy search). The id is the SAP material number.
* Breadcrumbs: `GET /proxy/api/v1/categories/product-breadcrumbs/EE/{id}` returns the category chain array (VERIFIED-CURL, OBSERVED-IN-BROWSER).
* Similar/substitute suggestions: `GET /proxy/api/v1/recommendations/product-recommendation?id={id}&limit=25&type=alternative` (also `type=recommendation`) returns `{id, inventories:[Inventory]}` (OBSERVED-IN-BROWSER; VERIFIED-CURL without `type`). Useful for picking replacements.

### 3.3 Categories (VERIFIED-CURL)

* Tree: `GET /proxy/api/v1/categories/tree` returns 11 top-level nodes, 626 total, ~420 KB (`categories.json`, trimmed to two branches). Node:
  `{categoryId (uuid), name, names:[{language: et|en|ru, name}], shortId ("2KA9"), url, fullUrl ("c/2KA9/piimatooted-ja-munad/kohupiimatooted/kodujuustud"), type ("Standard"), isOutOfStockVisible, parentShortId, parentCategoryId, position, icon, children:[...]}`.
  Cache it; it is large.
* Listing: `GET /proxy/api/v1/inventory/category/{shortId}?Offset=0&Limit=60[&Ordering=priceAsc][&BrandFilter=..][&CountryFilter=..][&DiscountFilter=..][&AttributeFilter=..]`.
  Same response as search, plus `categoryMetadata {type, url, displayNames[]}` and without `source`/`request`.
  Parent categories include all descendants (`GAAR` count 1005). `Limit` max 200 (same validator).
  The UI also sends `Depth` and `CategoryShortId` for collection pages (**FROM-JS**).
  Fixtures: `category-2KA9-kodujuustud.json`, `category-GAAR-offset60-priceAsc.json`.
* Collections/promos (**FROM-JS**): `/api/v1/inventory/collection/{shortId}`, `/api/v1/inventory/collection/{shortId}/category-tree`, `/api/v1/inventory/promotion/{promotionId}`, `/api/v1/inventory/section?id=homepage-popular-products&limit=33&source=recommendation&allowCartItems=false` (section call seen in browser).
* Web URLs: category `https://barbora.ee/{fullUrl}`, product `https://barbora.ee/p/{slug}` (the `/toode/` form is legacy).

### 3.4 Images (VERIFIED-CURL)

Base `https://cdn.barbora.ee/products/<uuid>` + suffix:

| Suffix | Result (2 products sampled) |
|--------|---------------------------|
| `.png` (`imagesOriginal`) | 370x258 |
| `_s.png` (search `image`) | 194x148 thumbnail |
| `_m.png` (product `images`) | same bytes as original |
| `_l.png`, `_m2.png` | tight crop (e.g. 171x252), what the web UI renders (desktop `_l`, mobile `_m2`) |
| `_s.avif`, `_m.avif`, `_l.avif`, `_m2.avif` | AVIF versions (served as `application/octet-stream`) |
| bare `.avif`, any `.webp`/`.jpg`, unknown size | `403` |

UI logic (**FROM-JS**): take `imagesOriginal[0]`, replace `.<ext>` with `_<size>.<ext|avif>`; tries `_l.avif`, then `_l.png`, then placeholder.

### 3.5 Other anonymous helpers (VERIFIED-CURL)

* `GET /proxy/api/v1/config/eshop` returns `{"defaultShopCode":"T032"}`.
* `GET /proxy/api/v1/address/cities` returns `{cities:[{id,title,regionId}]}` (Tallinn = 1).
* `GET /proxy/api/v2/address/suggest?cityId=1&query=Tammsaare%20tee` returns a string array of full addresses (`address-suggest-v2.json`).
* `GET /proxy/api/v1/service-zone` returns a GeoJSON FeatureCollection of the delivery area.
* `GET /proxy/api/v1/payments/methods/public` returns banks (EVERYPAY/NEOPAY BICs) and Adyen raw methods (`payment-methods-public.json`).
* CMS: `/api/v1/cms/{marketing-popup,info-banners,carousel-banners,main-menu-bar,homepage-layout,homepage-banners,info-pages,shop-in-shop}`, `/api/v2/cms/homepage-layout`.

---

## 4. Cart

### 4.1 Anonymous: stateless guest-cart pricing (VERIFIED-CURL)

`POST /proxy/api/v1/guest-cart`, no cookie needed:

```json
{"items":[{"id":"000000000000917431","quantity":2},
          {"id":"000000000001126360","quantity":1,"substitutesAllowed":false}]}
```

Item fields accepted (from `useCartData-*.js`, **FROM-JS**): `id`, `quantity`, `pickingActionSelected?`,
`substitutesAllowed?`, `donationCategoryId?`. The response is the full priced cart, same shape as the
logged-in `GET /cart`:

```
{ cart: { items:[{id,title,price (line total),quantity,unit,comparativeUnit,url,image,status,
                  substitutesAllowed,availableForDonations,donationCategoryId,isAlcohol,
                  type:"Product"|"Bundle" (Bundle has items[])}],
          substitutesStatus: "fullyEnabled"|"partiallyEnabled"|"disabled",
          allItemsActive, inactiveItemCount, ageRestriction:{status,minimumAge},
          summary:{prices:{totalPrice, productPriceWithTareAndDiscounts, discount, deliveryFee,
                           packagingFee, packagingFeeThresholds[], smallCartFee, smallCartFeeThreshold,
                           couponDiscount, loyaltyProgramPoints, ...},
                   progressBar:{currentProductSum, minimalSumToMakeOrder (19.99), minimalSumForFreeDelivery}},
          shopCode, physicalShopCode, coupons[], orderAdditions[] },
  adjustments: [{type:"quantityMaximumReached", ...}] }
```

Fixtures: `guest-cart-request.json`, `guest-cart-response.json`. Nothing is stored server-side: the web
client keeps guest items in `localStorage["FE_GUEST_CART"]` (zustand, 14-day expiry) and replays them.
The guest-cart **UI is switched off in production** (`window.ENV.flags.FE_NEXT_Guest_Cart: false`):
clicking "Ostukorvi" while logged out opens a "log in or register" dialog and sends no request
(OBSERVED-IN-BROWSER), and `/cart` redirects to `/`. After login the UI merges with
`POST /api/v1/cart/item/from-guest-cart` (**FROM-JS**). For the adapter, this endpoint can validate and
price a planned basket before login.

### 4.2 Logged-in cart (FROM-JS; 401 anonymously, VERIFIED-CURL)

All under `/proxy/api/v1`, cookie session, JSON bodies.

| Method & path | Body / query | Notes |
|---------------|--------------|-------|
| `GET /cart` | | cart object as above (opId `cartGetCart`) |
| `GET /cart/summary` | | `summary` part only |
| `POST /cart/item` | `{"id":"<18-digit>","quantity":1,"pickingActionSelected":true?}` | add; UI uses `unit.initialValue` as quantity |
| `PATCH /cart/item/{id}` | any of `{"quantity":n}`, `{"substitutesAllowed":bool}`, `{"pickingActionSelected":bool}`, `{"donationCategoryId":"<uuid>"\|null}` | UI debounces quantity changes 1 s |
| `DELETE /cart/item/{id}` | | remove one line |
| `DELETE /cart/item?ignoreActive=false` | | clear the whole cart |
| `DELETE /cart/item?ignoreActive=true` | | remove only out-of-stock lines |
| `PATCH /cart` | `{"substitutesAllowed":bool}` (all lines) or `{"coupon":{"code":"..","agreeToReceiveGifts":bool}}` or `{"orderAddition":{"orderId":".."}}` | cart-level settings |
| `POST /cart/validate` | | stock/price validation before checkout |
| `POST /cart/item/from-saved-cart` / `from-shared-cart` / `from-guest-cart` | `{"sharedCartId":".."}` etc. | bulk add |
| `POST /cart/age-verification/initiate`, `/verify` | | alcohol age check |

M4tasG's client uses exactly `POST /cart/item {id,quantity}`, `PATCH /cart/item/{id} {quantity}`,
`DELETE /cart/item/{id}` with headers `x-target`/`x-source: EE_MAIN_WEB` and the cookie jar (**FROM-REF-REPO**).
cergfix notes that adding an out-of-stock product still returns 200 with the line `status:"suspended"`
(legacy API), so re-read the cart and check each line's `status` (**FROM-REF-REPO**).

### 4.3 Substitution ("do not replace")

* Per item: `PATCH /cart/item/{id}` `{"substitutesAllowed": false}` (**FROM-JS**). The guest-cart endpoint honours the same flag per item (**VERIFIED-CURL**, line came back `substitutesAllowed:false`, cart `substitutesStatus:"partiallyEnabled"`). Default is `true`.
* Whole cart: `PATCH /cart` `{"substitutesAllowed": bool}` (**FROM-JS**).
* Account default: `PUT /user/substitutes` `{"allowed": bool}`; read it from `GET /user/info` (`substitutesAllowed`) (**FROM-JS**).

---

## 5. Login (FROM-JS; validation VERIFIED-CURL)

* Methods on `/login` (OBSERVED-IN-BROWSER): email + password ("Jäta mind meelde"), Facebook, Google, Apple ID. **No Smart-ID / Mobile-ID / ID-card**, no captcha seen.
* `POST /proxy/api/v1/auth/login`, `Content-Type: application/json`:
  `{"email":"...","password":"...","rememberMe":true|false}`. The UI ignores the response body (cookie session); the error code `invalidCredentials` comes back as a 400 with `{code}`.
  Empty body gives `400 validationError` with `emailRequired`, `emailInvalidFormat`, `passwordRequired` (VERIFIED-CURL, `error-login-validation.json`).
* `POST /auth/social-login` `{"provider":"GOOGLE|FACEBOOK|APPLE","accessToken":"<provider token>","tokenExpiration":<min>,"rememberMe":true}`; `POST /auth/logout`; `remind-password`, `reset-password`, `change-password`, `register`, `initiate-registration`, `confirm-email`, `resend-email-confirmation`, `social-register`.
* M4tasG signs in over plain HTTP: posts that body with `origin`, `referer: https://barbora.ee/login`, `x-target: EE_MAIN_WEB`, `redirect: manual`, and stores every `Set-Cookie` from the 200 response as the session (**FROM-REF-REPO**). cergfix reports the same request is blocked without a browser-generated `X-Fingerprint` and uses Playwright instead (**FROM-REF-REPO**). **Open: needs one real login test.**
* Session check: `GET /proxy/api/v1/user/info` (401 when signed out).

---

## 6. Delivery address and time slots (FROM-JS; 401 anonymously, VERIFIED-CURL)

| Method & path | Body | Notes |
|---------------|------|-------|
| `GET /address` | | `{addresses:[{id, firstName, lastName, phone, postCode, cityId, cityName, address, addressWithFlat, flat, floor, doorCode, houseEntranceNo, addressName, addressType (HOME/WORK), comment, latitude, longitude, isSelectedForCart, isPriorityDeliverySelected, addressMetadata:{isPickupPoint, isDriveInAvailable, isPriorityDeliveryAvailable, deliveryMethodType:"ADDRESS", defaultAddress, shouldRequestUserClarification}}]}` (shape from MSW mock data) |
| `POST /address` | address form fields + `{"deliveryMethodType":"ADDRESS","forceChange":true,"phone":"+372..."}` | create |
| `PUT /address` / `DELETE /address/{id}` | | edit / delete |
| `POST /cart/delivery-address/validate` | `{"deliveryAddressId":".."}` | preview product/slot changes |
| `PUT /cart/delivery-address` | `{"deliveryAddressId":"..","forceChange":true}` | select the cart's address (determines shop and slots) |
| `GET /timeslot` | (no params, uses the cart address) | grid: `{reservationExpiration, additionReservationExpiration, gridSettings:{days[],hours[]}, days:[{id:"2026-11-26", hours:[{id, deliveryTime:"2026-11-26T16:00:00", hour:"16:00 - 17:00", price, defaultPrice, availableAlcohol, showEarlierOption}]}], priorityDeliveryInformation:{dayId,timeslotId,status,price}}` |
| `GET /timeslot/summary` | | `{reservationExpiration (s), earliest:{id,dayId,deliveryTime,hour,price,...}, selected?:{...}, isPriorityDeliverySelected, ...}` |
| `POST /api/v2/timeslot/reserve` | `{"dayId":"2026-11-26","timeslotId":"<hour.id up to the first '~'>","forceChange":false}` | `forceChange:true` after a `...ProductChange` error confirms dropping items. Errors: `timeslotNotAvailable`, `timeslotNotAvailableForAlcohol`, `timeslotIsUnavailableBecauseOfAlcoholSellingDelay`. Response has `selected`. |
| `GET /api/v2/cart/payment-due-date` | | |

Pickup points / parcel lockers: the EE web UI only offers `deliveryMethodType: "ADDRESS"`; the address
object has `isPickupPoint`/`isDriveInAvailable` flags, but no pickup-point list endpoint exists in the
bundle. **Open.**

---

## 7. Order placement and payment (FROM-JS only, never called)

1. `POST /proxy/api/v1/cart/submit` (the UI sends it as a *synchronous* XHR):
   ```json
   {"paymentMethodInformation":{"paymentReference":"EVERYPAY_CARD","provider":"EVERYPAY","name":"EVERYPAY_CARD","isInvoiceRequired":false,
                                "bicCode":"<bank BIC, bank methods only>","truncatedPanCode":"<saved card, card methods only>"},
    "agreeWithTermsAndConditions":true}
   ```
   Returns `{orderId, additionId, price}`. **This creates the order.**
   `paymentMethodInformation` presets (`checkout-C1RsO16u.js`):
   `PAY_ON_DELIVERY {paymentReference:"CARDONDELIVERY",provider:"BARBORA"}`, `CARD_EVERYPAY {EVERYPAY_CARD/EVERYPAY}`,
   `CARD_ADYEN {ADYEN_PAYMENTCARD/ADYEN}`, `ONLINE_BANKS_EVERYPAY {EVERYPAY_BANK/EVERYPAY}`, `ONLINE_BANKS_NEOPAY {NEOPAY/NEOPAY}`,
   `PROFORMA {NOTSELECTEDYET/BARBORA}` (invoice), Apple Pay / Google Pay variants.
2. Payment initiation (header `x-source` sent, empty):
   * Card on delivery: `POST /payments/barbora/initiate` `{"orderId","additionId":null,"amount":<price>,"currency":"EUR","type":"CARD","method":"cardOnDelivery","isInvoiceRequired":false}`. No redirect, so this is the only flow with no browser step, if the account is offered card-on-delivery (`GET /payments/methods`, auth). Public methods for EE did not list it.
   * EveryPay card: `POST /payments/everypay/initiate` `{"orderId","additionId","amount","currency":"EUR","method":"card"?,"type":"CARD","returnUrl":"https://barbora.ee/payment/paymentsuccess?orderId=..","locale":"et","email","token":"<stored card token or ''>","isInvoiceRequired",shipping,billing}` returns a payment URL (3DS in the browser). `POST /payments/everypay/initiate/token`, `DELETE /payments/everypay/tokens/{token}`.
   * Banks: `POST /payments/everypay/initiate` or `/payments/neopay/initiate` `{orderId, amount, currency, method:<BIC>, type:"BANK", returnUrl, additionId, isInvoiceRequired}`.
   * Adyen: `POST /payments/adyen/initiate`, `/payments/adyen/submit`, `DELETE /payments/adyen/stored-details?recurringDetailReference=`.
3. `PUT /order/{id}/finalize`; summary `GET /api/v2/order/{id}/summary`.

Order additions ("tellimuse täiendamine"): `PATCH /cart {"orderAddition":{"orderId":".."}}`, `POST /order/{id}/addition`.

---

## 8. Order history, favorites, lists (FROM-JS; auth)

* `GET /proxy/api/v1/order?limit=20&offset=0` returns `{items:[order], count, offset}`; order fields used: `deliveryDate`, `timeslotPeriodFrom`, `timeslotPeriodTo`, `orderStatus`, `amount`, `paymentType`, `deliveryAddress`, `isAdditionAvailable`, `additionInitiationValidUntil`...
* `GET /order/{id}/information` (mock shape: `{id,status,orderStatus,amount,savedAmount,paymentType,deliveryAddress,deliveryDate,timeslotPeriodFrom,timeslotPeriodTo,isAdditionAvailable,cartId,couponCode,deliveryFee,smallCartFee,packagingFee,items:[{id,name,img,category,price,quantity,unit,isDonation}]}`), `GET /order/{id}/item`, `/order/{id}/proforma`, `/proforma-summary`, `/proforma-payment`.
* Legacy (**FROM-REF-REPO**): `GET /api/eshop/v1/order/list?limit=N&offset=0&filters=<json>`, `GET /api/eshop/v1/order/info?orderid=` (Basic header plus cookie). Every order includes the packaging-fee line `000000000000009170` ("E-kaubanduse pakenditeenuste tasu"); skip it when re-ordering.
* Favorites are a saved cart: add `POST /saved-cart/favorite/item {"id":"<product id>"}`. Remove or move: `PATCH /saved-cart-item/{productId}/membership {"addToSavedCartIds":[..],"removeFromSavedCartIds":[..]}`; read `GET /saved-cart-item/{id}/membership`. `inFavorites` on inventory items reflects state when logged in.
* Lists: `GET /saved-cart/summary`, `GET /saved-cart/section`, `GET /saved-cart/{id}/item?Offset&Limit`, `POST /saved-cart {"name","populateWithCart":bool}`, `PATCH /saved-cart/{id} {"populateWithCart":true}` (overwrite with current cart), `DELETE /saved-cart/{id}`.
* Shared carts: `POST /shared-cart`, `GET /shared-cart/{id}/summary`, `GET /shared-cart/{id}/item` (the last two have no auth in the SDK), `DELETE /shared-cart/{id}`; web URL `/my-items/shared/{id}`.
* Previously bought: `GET /recommendations/order-history-recommendation`, `/recommendations/recent-order-categories`.
* User: `GET /user/info`, `PATCH /user`, `PUT /user/{name,language,loyalty-card,consents,gift-consent,substitutes}`, `DELETE /user/loyalty-card`, `GET/PUT/DELETE /company-details`.

---

## 9. Barbora's own MCP proof of concept (VERIFIED-CURL)

The route manifest exposes `routes/resource.mcp.60a5371393cdac6b` and `window.ENV.flags.FE_NEXT_Mcp_Server_Poc: true`.
`POST https://barbora.ee/resource/mcp/60a5371393cdac6b` (JSON-RPC 2.0, `Accept: application/json, text/event-stream`, no auth) answers MCP `initialize` (`serverInfo: barbora-poc 0.1.0`, instructions still mention Lithuania) and `tools/list` (`mcp-poc-tools-list.json`):

* `search_products {queries:[string] (1..20)}` returns top matches per query with short ids (`"917431"`), price, unit, pricePerUnit, status, promotion.
* `create_cart_link {items:[{id,quantity}] (1..50)}` returns `{"url":"https://barbora.ee/cart?aiCart=917431:1", "note":"...Nothing is added to the cart or ordered..."}` (`mcp-poc-create-cart-link.json`).

The `aiCart` deep link (`?aiCart=<id>:<qty>,<id>:<qty>`, ids 1..18 digits, padded to 18, max 50) opens an
"add all to cart" preview in the user's own browser session (`ai-cart-preview-*.js`, **FROM-JS**), but it
is gated by `FE_NEXT_Ai_Cart_Poc`, which is currently `false`, so the link may do nothing today. Undocumented POC: do not depend on it.

---

## 10. SDK operation map (FROM-JS, `react-query.gen-BYtONWds.js`)

Generated by hey-api from Barbora's OpenAPI spec. Prefix every path with `/proxy`. "auth" means `security: bearer` (cookie session via the proxy).

```
GET    /api/v1/search/constructor/search        searchConstructorSearch            anon (verified)
GET    /api/v1/search/constructor/autocomplete  searchConstructorAutocomplete      anon (verified)
GET    /api/v1/search/autocomplete              searchSearchAutocomplete           anon
GET    /api/v1/search/placeholder               searchSearchPlaceholder            anon (verified)
GET    /api/v1/product/{id}                                                        anon (verified)
GET    /api/v1/product/by-url/{url}             productProductByUrl                anon (verified)
GET    /api/v1/categories/tree                  categoriesGetTree                  anon (verified)
GET    /api/v1/categories/product-breadcrumbs/{countryCode}/{matnr}                anon (verified)
GET    /api/v1/inventory/category/{shortId}     inventoryCategoryInventory         anon (verified)
GET    /api/v1/inventory/collection/{shortId}[/category-tree], /inventory/promotion/{promotionId}, /inventory/section   anon
GET    /api/v1/recommendations/{product-recommendation,category-best-sellers,recent-order-categories}               anon
GET    /api/v1/recommendations/{cart-recommendation,modal-recommendation,order-history-recommendation}             auth
POST   /api/v1/guest-cart                                                          anon (verified)
GET    /api/v1/cart | /cart/summary                                                auth
PATCH  /api/v1/cart                                                                auth
POST   /api/v1/cart/item | /cart/item/from-{guest,saved,shared}-cart               auth
PATCH  /api/v1/cart/item/{id}   DELETE /api/v1/cart/item/{id}   DELETE /api/v1/cart/item   auth
POST   /api/v1/cart/validate | /cart/submit | /cart/age-verification/{initiate,verify}      auth
PUT    /api/v1/cart/delivery-address   POST /api/v1/cart/delivery-address/validate          auth
GET    /api/v2/cart/payment-due-date                                               auth
GET    /api/v1/address  POST/PUT /api/v1/address  DELETE /api/v1/address/{id}      auth
GET    /api/v1/address/cities   GET /api/v2/address/suggest   GET /api/v1/service-zone     anon (verified)
GET    /api/v1/timeslot | /timeslot/summary   POST /api/v2/timeslot/reserve        auth
GET    /api/v1/order  /order/{id}/{information,item,proforma,proforma-payment}     auth
GET    /api/v1/order/{id}/{proforma-summary,public-proforma-payment}               anon (needs order id)
PUT    /api/v1/order/{id}/finalize   POST /api/v1/order/{id}/addition              auth
GET    /api/v2/order/{id}/summary                                                  auth
GET    /api/v1/payments/methods (auth)  /payments/methods/public (anon, verified)
POST   /api/v1/payments/{barbora,everypay,neopay}/initiate, /everypay/initiate/token, /neopay/cancelled   (no bearer in SDK; cookie)
POST   /api/v1/payments/adyen/{initiate,submit}   DELETE /payments/adyen/stored-details   auth
POST   /api/v1/auth/{login,logout,register,initiate-registration,confirm-email,resend-email-confirmation,
                     remind-password,reset-password,social-login,social-register}  anon
POST   /api/v1/auth/change-password                                                auth
GET    /api/v1/user/info  PATCH/DELETE /api/v1/user  PUT /user/{name,language,loyalty-card,consents,gift-consent,substitutes}  auth
GET/POST/PATCH/DELETE /api/v1/saved-cart..., /saved-cart-item/{id}/membership, /shared-cart...   auth (shared-cart reads anon)
GET    /api/v1/config/eshop, /donation-category, /cms/*, /api/v2/cms/homepage-layout                  anon
```

---

## 11. Open unknowns

1. Does `POST /proxy/api/v1/auth/login` work from curl without a browser-made `X-Fingerprint` cookie? Exact session cookie name(s) and lifetime (`rememberMe`)? Needs one real login by the user.
2. Real response shapes for authenticated endpoints (cart is known via guest-cart; timeslot/address/order shapes come from Lithuanian MSW mock data in the bundle).
3. Whether card-on-delivery (`CARDONDELIVERY`) is offered in Estonia for the account. It is the only payment flow without a browser redirect. Otherwise EveryPay/bank payments return a URL the user must open.
4. Pickup points / drive-in: flags exist on addresses, but there is no list endpoint in the web bundle.
5. Whether `aiCart` deep links get enabled (`FE_NEXT_Ai_Cart_Poc`).
6. Burst threshold for the Cloudflare 429 (not reproduced; the documented app limit is 3000 requests per 600 s).

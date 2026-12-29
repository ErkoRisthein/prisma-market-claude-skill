# Selver (selver.ee) web API reference

Vue Storefront 1 + Magento 2. Verified 2026-11-25 with curl (anonymous) and in the user's logged-in
Chrome (read-only). Labels: **VERIFIED** (called), **FROM-JS** (seen in the site bundles only).

## Catalogue (anonymous, VERIFIED)

| Call | Notes |
|---|---|
| `POST https://eucs3v2.ksearchnet.com/cs/v2/search` | Klevu, the site's search box. Body `{context:{apiKeys:["klevu-14410928010151845"]}, recordQueries:[{id, typeOfRequest:"SEARCH", settings:{query:{term}, limit, offset, sort: RELEVANCE\|PRICE_ASC\|PRICE_DESC, typeOfRecords:["KLEVU_PRODUCT"]}}]}`. Gives ranking, `sku`, `salePrice`, `inStock`, total. |
| `POST /api/catalog/vue_storefront_catalog_et/product/_search` | Elasticsearch proxy. Body `{query, size, from, _source:[fields]}`. Full records: `product_main_ean`, `product_nutr_*` (energy "393.3kJ/94kcal", proteins, carbohydrates, sugars, fats, fats_acids, salt per 100 g), `product_ingrediens` (allergens in `<bold>`), `product_allergens`, `product_volume`, `product_weight_step` ("0.30"), `unit_price`, `image`, `url_path`, `category[]`, `stock.product_id`, `prices[]`. |
| ↳ gotcha | With `_source` the proxy **blanks** `final_price_incl_tax`/`price_incl_tax`. `prices[]` is the truth: group 0 = guest price (`final_price`, `original_price`), group 1 = basic logged-in customer. Higher groups can have personal discounts (often 10%), and which groups get them changes over time. Only the account's own `group_id` from `/api/user/me` says what it pays; never take the lowest price of all groups. |
| `GET .../product/_search?q=…` | query-string search, poor ranking; fallback when Klevu is down |
| `POST .../category/_search` | categories: `id, name, parent_id, url_path, slug, product_count, children_count, include_in_menu`; root "e-Selver" id 3. Products of a category: product query with `terms category_ids`, `status 1`, `visibility [2,3,4]`. |
| `GET /api/stock/list?skus=A,B` | live stock keyed by `product_id`; literal commas; one unknown SKU fails the call |
| images | `https://www.selver.ee/img/<w>/<h>/resize<image>` (JPEG) |

## Cart (VERIFIED, guest and customer)

Query on every call: `token=<customer token or guest cart token>&cartId=<cart>`.

| Call | Body / notes |
|---|---|
| `POST /api/cart/create` | → guest cart token (string); with `token=<customer>` → customer cart id (numeric) |
| `GET /api/cart/pull` | lines `{item_id, sku, qty, name, price (excl. VAT), extension_attributes.tkg_do_not_replace}`; expired → `404 "No such entity"` |
| `POST /api/ext/tkg-sales/cart/add-cart-items?storeCode=et` | `{cartId, cartItems:[{sku, qty}]}` |
| `POST /api/cart/update` | `{cartItem:{item_id, sku, qty, quote_id}}` sets qty; wrong weight multiple → `400 "Toote samm on muutunud (0.3)"` |
| `POST /api/cart/delete` | `{cartItem:{item_id}}` |
| `GET /api/cart/totals` | real prices incl. VAT per item, `total_segments` (subtotal, shipping, packaging 0.50, grand_total) |
| `GET/POST /api/ext/tkg-sales/cart/{get,update}-flags` | `{flags:{extension_attributes:{tkg_all_do_not_replace, packaging_type, tkg_use_paper_bag, vaimo_order_comment}, items:[{item_id, extension_attributes:{tkg_do_not_replace}}]}}`; **`extension_attributes` must always be sent** (500 otherwise) |
| `POST /api/ext/tkg-sales/cart/truncate` | empty the cart |
| `POST /api/ext/tkg-sales/share-cart/generate?token=` | `{guestMaskedCartId}` → code; URL `https://www.selver.ee/cart/restore-share/<code>` |

## Delivery (VERIFIED on a guest cart)

| Call | Notes |
|---|---|
| `POST /api/cart/shipping-methods` | `{address:{country_id:"EE", postcode, city, street:[…]}}` → pickup methods ("Tulen … järele", `timeslotshipping_<id>`) and, with an address, courier (`timeslotshipping_402` "Tellin kauba kulleriga (TALLINN)", 4.90–5.90 €) |
| `GET /api/ext/timeslot/is-postcode-valid/<postcode>` | `true/false` |
| `GET /api/ext/timeslot/get-method-data/<methodId>/<stationId=0>` | `{days, times, slots:[{id, date, time:"8-9", label:"4,90 €"\|"Kinni", enabled}]}` |
| `POST /api/ext/timeslot/reserve` | `{timeslotId, date}` (+ `stationId, email, telephone` for stations) → `{success, reservation}` (FROM-JS for the response) |
| `GET /api/ext/timeslot/get-reservation` | current reservation |
| `POST /api/cart/shipping-information` | `{addressInformation:{shippingAddress, billingAddress, shipping_method_code, shipping_carrier_code}}` |
| `GET /api/cart/payment-methods` | `makecommerce` (Pangalink), `tkmf_pay` |

## Account (VERIFIED read-only, logged in)

- Login: Partnerkaart SSO (`sso.partnerkaart.ee`, Smart-ID/Mobile-ID/ID-card/password) → `POST /api/ext/partnerkaart-auth/success/et`; tokens in localStorage `shop/user/current-token` (JWT) and `shop/user/current-refresh-token`.
- Token accepted as `?token=` or `Authorization: Bearer`. Refresh: `POST /api/user/refresh {refreshToken}` → new token.
- `GET /api/user/me` → profile + `addresses[]` (`default_shipping`).
- `GET /api/user/order-history?pageSize&currentPage` → Magento orders (`entity_id, increment_id, status, created_at, grand_total, items[]`).
- Favorites: `GET /api/ext/vsf-api-multi-wishlist/wishlists` → `{wishlists:[{id, name, products:[{id, product:{sku,name}}]}], productSkus}`; add `POST …/wishlists/products/add {wishlistId, wishlistItems:[{sku, quantity:1}]}`; remove `POST …/wishlists/products/remove {wishlistId:Number, wishlistItemsId:[itemId]}` (FROM-JS).
- After the SSO the site may stop at `/partnerkaart-auth/confirm` ("Palun kinnita oma andmed!": name, phone, e-mail, address). No token is stored until the customer submits that page.
- A token found in localStorage can be long expired: check `exp` or `/api/user/me` before treating the browser as logged in.
- With a customer token the shop uses the account's active cart whatever `cartId` says, also after an order has closed the old one.
- After login the site calls `POST /api/ext/tkg-sales/cart/merge` (guest → customer cart).

## Order and payment (FROM-JS, not yet called)

- `POST /api/order?token=` with the VSF order `{user_id, cart_id, products, addressInformation:{billingAddress, shippingAddress, shipping_method_code, shipping_carrier_code, payment_method_code, payment_method_additional}}`.
- MakeCommerce: `POST /api/ext/makecommerce/createOrderTransaction?token&cartId` → bank / card redirect.
- Browser flow, VERIFIED with a real order (the two calls above were not captured):
  - The site keeps its own copy of the cart in localStorage (`shop/cart/*`) and does not notice API changes. Remove those keys, load `/cart` and wait for the lines, then open `/checkout`; going straight there redirects away.
  - `#shipping`: the slot reserved over the API lasts 45 minutes. Until a slot is picked on the page, the shown total counts delivery twice.
  - `#payment`: bonus points (`#checkout-bonus-points-0`) become a `bonus_points` segment in the totals. Terms: `#cb-agreement-1`. The payment buttons are hidden until `#p_method_makecommerce` is chosen; they include Visa, MasterCard, Apple Pay, Google Pay, Wise, Revolut and the Estonian banks.
  - Clicking a payment button **creates the order** (status `pending`) and opens `payment.maksekeskus.ee`. Do not click twice.
  - Paid: the browser returns to `/cart/maksekeskus/success` and the status becomes `orderpick_waiting`, later `complete`. The number on the payment page has extra digits after the order number.
- The adapter prepares everything up to payment over the API and hands the payment step to the browser (`/checkout`); capture a real order to move the last step to the API.

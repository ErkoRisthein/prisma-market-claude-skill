---
name: groceries
description: >
  Grocery shopping at Estonian online stores: Selver (selver.ee), Barbora (barbora.ee) and Rimi (rimi.ee).
  Use when the user wants to search products, compare prices across stores, check nutrition/macros or
  ingredients, look at product pictures, build a cart, book a delivery slot, place an order, manage
  favorites, or plan the weekly family shop. Talks to the stores' own web APIs directly (fast, no browser),
  except for logging in and paying.
allowed-tools: Bash(*groceries*)
---

# Estonian grocery shopping (Selver, Barbora, Rimi)

One command, `scripts/groceries` (relative to this file), drives every store. It prints JSON. Store
ids: `selver`, `barbora`, `rimi`. Requires `uv` (`brew install uv`); dependencies install themselves.

```bash
groceries stores                 # what each store supports, fees and minimums
groceries <command> --help
```

Exit codes: 0 ok, 1 the store failed, 2 bad input or not supported by that store, 3 login needed.
Item specs everywhere: `ID:qty[:r]`. `qty` is pieces, or kg for goods sold by weight; `:r` allows a
substitute if the item is out of stock (see Substitution). Selver also accepts EANs as ids, Barbora
the short id (`917431`).

## 1. Find products

```bash
groceries search "kodujuust"                         # Selver by default
groceries search "kodujuust" -s all -n 5             # all stores in parallel
groceries search "täispiim" -s barbora,rimi --sort unit-price
groceries search "kanafilee" --full                  # adds nutrition (Selver), images, ingredients
```

- `--sort relevance|price|price-desc|unit-price`, `-n` limit, `--offset` paging.
- Results: id, name, price, `loyalty_price` (Partnerkaart / AITÄH / Rimi card; at Selver the logged-in
  account's own price, so log in before estimating a total), `unit_price` + `unit`
  (€/kg, €/l, €/tk), `pack_size`, `ean` (Selver), `brand`; `in_stock: false` and weight rules
  (`sold_by_weight`, `qty_step`) only when they matter.
- Present a table with name, price and unit price so the user can choose. Use Estonian search terms
  (`piim`, `leib`, `munad`, `kanafilee`, `kodujuust`).

```bash
groceries product <store> <id> [id...]     # nutrition per 100 g, ingredients, allergens, origin, pack size
groceries image <store> <id> [id...]       # downloads pictures, prints paths; then Read them
groceries categories <store> [parent] [--tree]
groceries category <store> <slug-or-code> [-n 50] [--offset N]
groceries locations <store>                # pickup points
```

Look at the picture when packaging matters (baby food pouch vs jar, pack size). Browse categories
when a keyword search misses (different naming, brand listings).

## 2. Compare stores

```bash
groceries compare "täispiim:2" "kodujuust" "banaan:1.5" -s all
```

For each line and store: the best match (`pick`, with qty and line total), the `cheapest_per_unit`
alternative and a few candidates, plus a total per store. Check the picks: the same query can match a
200 g pack in one store and 500 g in another, so compare `unit_price`. Mention fees and minimums from
`groceries stores` (Barbora 19.99 € minimum and packaging/small-cart fees, Rimi 20 € minimum, Selver
bag fee and courier price).

## 3. Cart

```bash
groceries validate <store> ID:qty[:r] ...     # availability, prices, estimated total; changes nothing
groceries cart <store>                         # view (real totals and fees from the store)
groceries cart <store> set ID:qty[:r] ...      # exact quantities; 0 removes
groceries cart <store> add ID:qty ...          # increase
groceries cart <store> remove ID ...
groceries cart <store> replace ID:qty ...      # make the cart exactly this
groceries cart <store> clear
groceries cart selver share                    # link that opens the cart in a browser
```

- Weight goods are rounded up to the store's step (Selver 0.3 kg, Rimi 0.7 kg bananas…); `warnings`
  say what changed. Rough weights: cucumber 0.3 kg, tomato 0.15 kg, banana 0.2 kg.
- Selver and Rimi keep a cart without login; Barbora keeps it locally and prices it through its API
  until login, then uses the account cart.
- Rimi may auto-add promo gifts (`note: "gift"`, 0 €).

## 4. Log in (once per store, then the session is reused over plain HTTP)

```bash
groceries auth <store>           # status
groceries auth <store> login     # returns Playwright code
groceries auth <store> import '<JSON the code returned>'
groceries auth <store> logout
```

Logins are protected (Smart-ID redirects, reCAPTCHA), so they happen in the Playwright browser:

1. Run `groceries auth <store> login`. Run the `playwright` code from its output with the Playwright
   MCP's `browser_run_code_unsafe` (`browser_run_code` in older versions). It opens the store's login
   page and waits up to 4 minutes; if the user is already logged in there it returns at once.
2. Tell the user to log in in that browser window themselves: Selver = "Logi sisse e-Selverisse →
   Erakliendina → Smart-ID"; Barbora = e-mail + password (1Password can fill it); Rimi = Smart-ID or
   e-mail + password (an e-mailed code may follow).
   **Never type the user's ID code, password or one-time codes, and never fetch them from a password
   manager.**
3. Pass the returned JSON to `groceries auth <store> import '<json>'`. It saves the session privately
   (mode 0600 under `~/.config/ee-groceries`) and reports `logged_in`.

Sessions last days to weeks (Selver refreshes its token automatically). Exit code 3 means log in again.

## 5. Delivery and ordering

```bash
groceries slots <store> [YYYY-MM-DD]       # courier slots for the account / .env address
groceries reserve <store> <slot-id>
groceries order <store> ID:qty[:r] ... [--slot ID] [--payment ...] [--dry-run]
groceries cards <store>                    # payment methods
groceries pay <store> <order-id>
```

What `order` does per store:

| Store | Over the API | In the browser |
|---|---|---|
| Selver | cart, substitution flags, courier note (`DRIVER_INFO`), slot reservation, delivery address and method | payment (bank link or card) on the prepared checkout page |
| Barbora | cart, flags, slot | confirm and prepay by card on barbora.ee/checkout (`--payment card-on-delivery` would submit over the API and leave payment to the courier: only if the user asks for it) |
| Rimi | cart, flags, slot reservation (home: saved address; pickup: `RIMI_PICKUP_STORE`) | payment on rimi.ee/checkout |

When `order` returns `payment.url`, open it for the user (Playwright `browser_navigate`) and let them
finish; do not click the final pay or confirm buttons for them. Use `--dry-run` to show what would happen.

Checkout addresses come from the store account (Selver, Barbora) or `.env`:

```env
FIRST_NAME=Jaan
LAST_NAME=Tamm
PHONE=+37255512345
EMAIL=jaan.tamm@example.com
DELIVERY_ADDRESS="Pärnu mnt 10, 10148 Tallinn"
APARTMENT=42
DRIVER_INFO="3. korrus, uksekood 1234"
RIMI_PICKUP_STORE=ER21               # optional: Rimi pickup instead of home delivery (`groceries locations rimi`)
SELVER_PICKUP_POINT=430              # optional: Selver pickup point / drive-in (`groceries locations selver`)
```

`.env` is read from the current directory (old `PRISMA_*` keys still work).

### Substitution (`:r`)

Every item defaults to **no substitution**: if it is out of stock the picker leaves it out. Append `:r`
to let the picker choose an equivalent.

- **Use `:r` for commodity items where any brand is fine**: eggs, plain produce (broccoli, bananas,
  onions), generic frozen vegetables. These go out of stock most and a substitute is welcome.
- **Leave it off for brand- or diet-specific items**: a specific milk or packaging, a named yogurt or
  curd brand, clean-ingredient liver pâté, a verified baby-food pouch (vs jar), fragrance-free care
  products. A silent swap there is worse than a missing item.

Build the item list once and reuse the same string for `validate`, `cart` and `order`.

## 6. After ordering, favorites

```bash
groceries orders <store> [list|detail ID|items ID] [-n 10]   # `items` prints ID:qty for re-ordering
groceries favorites <store> [list|add ID|remove ID]          # list returns full products with prices
```

Use favorites and order history for the weekly shop: start from favorites / last order's `items`,
vary where it makes sense, then validate.

## Weekly family shop: suggested flow

1. Ask what is needed this week (or start from `favorites` / last order `items`).
2. `search` (or `compare -s all` when the user wants the cheapest store); show options with unit prices
   and, for diet goals, `product` nutrition (protein, carbs, fat per 100 g).
3. Build one item list with `:r` where substitution is fine. `validate` it in the chosen store.
4. Show the list, prices, fees and estimated total. **Get explicit confirmation before ordering.**
5. `auth <store>` (log in if needed), `slots`, let the user pick, then `order ... --slot <id>`.
6. Finish payment in the browser when asked to, then `orders <store> list` to confirm.

## Rules

- Always `validate` before `order`, and confirm the full list, total and slot with the user first.
- No duplicate ids (the tool merges them, but keep the list clean).
- Keep track of what was added during the conversation.
- Never type the user's credentials or personal ID code anywhere; never press final pay/confirm buttons.
- Payment: prepay online by card at checkout. Never choose payment on delivery unless the user asks for it
  in that conversation, and say how each order will be paid before placing it.
- The first order in each store should be small and supervised; then check the slot, items and
  substitution settings on the store's own site.

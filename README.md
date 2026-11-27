# ee-groceries

Grocery shopping at Estonian online stores — **Selver**, **Barbora** and **Rimi** — from Claude Code.
It talks to the stores' own web APIs directly (no clicking through a browser), so searches take a
fraction of a second and come with nutrition, ingredients, unit prices and pictures.

> Prisma closed its e-shop on 1 Aug 2026; the original Prisma plugin lives on in git history (tag `v2.4.0`).

## Install

```
/plugin marketplace add ErkoRisthein/prisma-market-claude-skill
/plugin install ee-groceries
```

Needs [`uv`](https://docs.astral.sh/uv/) (`brew install uv`) and Google Chrome (for logging in and
paying); Python dependencies install themselves on first run.

Copy [`.env.example`](.env.example) to `.env` in your project and fill in delivery details. Nothing
personal lives in the plugin: your details stay in that `.env`, and sessions, cart ids and cookies in
`~/.config/ee-groceries` (readable only by you).

## What it can do

| | Selver | Barbora | Rimi |
|---|---|---|---|
| Search, sort by price / unit price | ✓ | ✓ | ✓ |
| Nutrition, ingredients, origin | ✓ (also EAN) | ✓ | ✓ |
| Pictures | ✓ | ✓ | ✓ |
| Categories, pickup points | ✓ | categories | ✓ |
| Cart with per-item substitution | ✓ (no login needed) | ✓ (priced locally until login) | ✓ (no login needed) |
| Compare a list across stores | ✓ | ✓ | ✓ |
| Delivery slots + reservation | ✓ (courier or pickup) | ✓ | ✓ (home or pickup) |
| Order | API up to payment | API up to payment | API up to payment |
| Favorites | ✓ | ✓ | ✓ |
| Order history | ✓ | ✓ | – |

Logging in happens once per store in a browser (Smart-ID / password; you type it yourself), then the
session is reused over plain HTTP. Payment is yours too: the plugin fills the cart, books the slot and
sets the address, then opens the store's checkout, where you pay by card or bank link. (Barbora can
also take the order fully over the API with card payment to the courier; it's off unless you ask.)
All three stores have taken real orders this way (November 2026).

## Fees and minimums

| | Selver | Barbora | Rimi |
|---|---|---|---|
| Minimum order | none seen | 19.99 € | 20 € |
| Delivery | 4.90–5.90 € by slot, never free | 2.99 €, free from 69.99 € | 4.99 €, free from 69.99 € |
| Other fees | bag 0.50 € | packaging 1.69–4.99 € by basket; +1.49 € under 34.99 € | packing 1.19 € and up by basket |

Rule of thumb: fees stay around 5% of the basket from ~100 € at Selver and ~70 € at Barbora and Rimi.
`groceries stores` prints the current notes; carts show the real fees the store charges.

## Usage

> /groceries plan this week's shop for a family of four, cheapest store, high protein

> /groceries compare milk, eggs, black bread and cucumbers in all three stores

> /groceries what's the cheapest Greek yogurt per kilo at Barbora?

> /groceries order my Selver favorites again for Saturday morning

> /groceries split this list between Barbora and Rimi so both get free delivery

## Development

```bash
uv run python -m unittest discover -s tests -t .     # unit tests against recorded store responses
ee-groceries/skills/groceries/scripts/groceries search piim -s all
GROCER_DEBUG=1 ...                                   # log every HTTP request to stderr (contains your tokens: don't share it)
ee-groceries/skills/groceries/scripts/groceries selftest   # live check of every store's endpoints
```

Recorded test fixtures use made-up people and ids (Jaan Tamm, `+37255512345`, cart `1234567`); keep it
that way when recording new ones.

Code: `ee-groceries/skills/groceries/scripts/grocer/` — `stores/base.py` is the store interface;
adding a shop means one `stores/<id>.py` (plus a parser module if the shop only serves HTML, like
`stores/rimi_html.py`) and a line in `stores/__init__.py`. API notes per store: `docs/api/`.

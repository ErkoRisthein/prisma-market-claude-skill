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

Needs [`uv`](https://docs.astral.sh/uv/) (`brew install uv`) and, for logging in, the
[Playwright plugin](https://github.com/anthropics/claude-plugins-official)
(`/plugin install playwright@claude-plugins-official`).

Copy [`.env.example`](.env.example) to `.env` in your project and fill in delivery details.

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
| Order | API up to payment | fully API (card on delivery) or checkout | API up to payment |
| Favorites | ✓ | ✓ | ✓ |
| Order history | ✓ | ✓ | – |

Logging in happens once per store in a browser (Smart-ID / password; you type it yourself), then the
session is reused over plain HTTP.

## Usage

> /groceries plan this week's shop for a family of four, cheapest store, high protein

> /groceries compare milk, eggs, black bread and cucumbers in all three stores

> /groceries what's the cheapest Greek yogurt per kilo at Barbora?

> /groceries order my Selver favorites again for Saturday morning

## Development

```bash
uv run python -m unittest discover -s tests -t .     # unit tests against recorded store responses
ee-groceries/skills/groceries/scripts/groceries search piim -s all
GROCER_DEBUG=1 ...                                   # log every HTTP request to stderr
```

Code: `ee-groceries/skills/groceries/scripts/grocer/` — `stores/base.py` is the store interface;
adding a shop means one `stores/<id>.py` (plus a parser module if the shop only serves HTML, like
`stores/rimi_html.py`) and a line in `stores/__init__.py`. API notes per store: `docs/api/`.

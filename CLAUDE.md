# ee-groceries plugin

Claude Code plugin for grocery shopping at Estonian online stores: Selver, Barbora, Rimi.

## Structure

- **Marketplace manifest** (`.claude-plugin/marketplace.json`) — lists the plugin for `claude plugin marketplace add`
- **Plugin** (`ee-groceries/`) — the installable plugin; one skill, `skills/groceries/SKILL.md`
- **CLI** (`ee-groceries/skills/groceries/scripts/groceries`) — `uv run --script` entry point, Python package `grocer/` next to it
  - `stores/base.py` — the store interface every adapter implements; capabilities = overridden methods
  - `stores/selver.py`, `stores/barbora.py`, `stores/rimi.py` (+ `stores/rimi_html.py`, the only code that knows Rimi's HTML)
  - `models.py` store-neutral records, `http.py` (urllib, retries, cookies, bot-wall detection), `auth.py` (browser login → session import), `compare.py`, `cli.py`
- **Tests** (`tests/`) — stdlib unittest against recorded responses in `tests/fixtures/<store>/`; run `uv run python -m unittest discover -s tests -t .`
- **API notes** (`docs/api/<store>.md`) — endpoints, what is verified vs read from the site's JS

## Key technical details

- Everything is direct HTTP to the stores' own APIs; a browser is used only to log in (reCAPTCHA / Smart-ID) and to pay
- Selver: Klevu search + Vue Storefront catalogue (`prices` list is the source of truth; `_source` blanks computed price fields), Magento cart; `update-flags` must always include `extension_attributes`
- Barbora: `barbora.ee/proxy/api`, cookie session; stateless `guest-cart` prices a basket without login; card-on-delivery allows fully-API orders
- Rimi: Laravel session (cookies + `X-XSRF-TOKEN`), HTTP 440/419 = renew session; JSON-LD has raw control chars (parse with `strict=False`); Rimi rounds weight goods down, the adapter re-sends rounded up
- Never type the user's ID code or passwords; logins are done by the user in the Playwright window
- State (cart ids, tokens, cookies) in `~/.config/ee-groceries` (mode 0600); profile in `.env`

"""Store-neutral records. Every adapter returns these, so output looks the same for every store."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field


def compact(value):
    """Drop None, empty strings, empty lists and dicts, recursively. Keeps 0 and False."""
    if isinstance(value, dict):
        out = {k: compact(v) for k, v in value.items()}
        return {k: v for k, v in out.items() if v is not None and v != "" and v != [] and v != {}}
    if isinstance(value, list):
        return [compact(v) for v in value]
    return value


class Record:
    def to_dict(self) -> dict:
        return compact(asdict(self))


@dataclass
class Nutrition(Record):
    per: str = "100g"
    kcal: float | None = None
    protein: float | None = None
    carbs: float | None = None
    sugar: float | None = None
    fat: float | None = None
    saturated_fat: float | None = None
    fibre: float | None = None
    salt: float | None = None

    def is_empty(self) -> bool:
        return all(getattr(self, k) is None for k in ("kcal", "protein", "carbs", "fat", "sugar", "salt"))


@dataclass
class Product(Record):
    store: str
    id: str
    name: str
    price: float | None = None           # per piece, or per kg/l for goods sold by weight
    regular_price: float | None = None   # before a discount, only when discounted
    discount_pct: int | None = None
    loyalty_price: float | None = None   # with the store's loyalty card (Partnerkaart, AITÄH, Rimi card)
    unit_price: float | None = None      # comparison price
    unit: str | None = None              # what unit_price is per: kg, l, tk
    pack_size: str | None = None
    sold_by_weight: bool | None = None
    qty_step: float | None = None
    min_qty: float | None = None
    in_stock: bool | None = None
    ean: str | None = None
    brand: str | None = None
    category: str | None = None
    origin: str | None = None
    url: str | None = None
    image: str | None = None
    nutrition: Nutrition | None = None
    ingredients: str | None = None
    allergens: str | None = None
    age_restricted: bool | None = None
    frozen: bool | None = None


@dataclass
class SearchResult(Record):
    store: str
    query: str
    total: int | None
    products: list = field(default_factory=list)
    offset: int = 0


@dataclass
class Category(Record):
    store: str
    id: str
    name: str
    slug: str | None = None
    parent: str | None = None
    count: int | None = None
    children: list = field(default_factory=list)


@dataclass
class CartLine(Record):
    id: str
    name: str | None
    qty: float
    price: float | None = None           # unit price incl. VAT
    total: float | None = None           # row total incl. VAT
    replace: bool | None = None          # substitution allowed
    line_id: str | None = None           # store's own line/item id
    in_stock: bool | None = None
    note: str | None = None


@dataclass
class Cart(Record):
    store: str
    lines: list = field(default_factory=list)
    subtotal: float | None = None
    fees: dict = field(default_factory=dict)
    total: float | None = None
    replace_all: bool | None = None
    warnings: list = field(default_factory=list)
    cart_id: str | None = None
    url: str | None = None


@dataclass
class Slot(Record):
    id: str
    start: str
    end: str
    price: float | None = None
    available: bool = True
    method: str | None = None            # delivery method / pickup point
    note: str | None = None


@dataclass
class Reservation(Record):
    id: str
    slot_id: str
    expires_at: str | None = None
    start: str | None = None
    end: str | None = None


@dataclass
class Location(Record):
    id: str
    name: str
    kind: str                            # courier, pickup, parcel-locker, store
    address: str | None = None
    price: float | None = None


@dataclass
class OrderLine(Record):
    id: str
    name: str | None
    qty: float
    price: float | None = None
    total: float | None = None
    replace: bool | None = None


@dataclass
class Order(Record):
    store: str
    id: str
    number: str | None = None
    status: str | None = None
    created: str | None = None
    delivery_start: str | None = None
    delivery_end: str | None = None
    total: float | None = None
    payment_status: str | None = None
    modifiable: bool | None = None
    lines: list = field(default_factory=list)


@dataclass
class Card(Record):
    id: str
    label: str
    expires: str | None = None
    default: bool | None = None


@dataclass
class BrowserStep(Record):
    """Something that has to happen in a real browser (login, bank/3DS)."""
    why: str
    url: str | None = None
    playwright: str | None = None        # code for the Playwright MCP's browser_run_code
    next: str | None = None              # the command to run afterwards

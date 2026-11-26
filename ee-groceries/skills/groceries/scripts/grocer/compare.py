"""Price a shopping list across stores: best match and cheapest-per-unit candidate per line."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from .items import ItemSpec
from .units import snap_qty


def _line_total(product, qty: float) -> tuple[float, float]:
    snapped, _ = snap_qty(qty, product.qty_step or 1, product.min_qty)
    return snapped, round((product.price or 0) * snapped, 2)


def brief(product) -> dict:
    return {k: v for k, v in {
        "id": product.id, "name": product.name, "price": product.price, "loyalty_price": product.loyalty_price,
        "unit_price": product.unit_price, "unit": product.unit, "in_stock": product.in_stock,
    }.items() if v is not None}


def compare(stores: dict, items: list[ItemSpec], candidates: int = 3, search=None) -> dict:
    """`stores` maps id -> Store. `items` use the item id field as the search query."""
    def run(job):
        store_id, item = job
        try:
            return job, stores[store_id].search(item.id, limit=candidates), None
        except Exception as e:  # one store failing must not sink the comparison
            return job, None, str(e)

    jobs = [(sid, item) for item in items for sid in stores]
    with ThreadPoolExecutor(max_workers=min(8, len(jobs) or 1)) as pool:
        results = {job: (res, err) for job, res, err in pool.map(run, jobs)}

    totals = {sid: 0.0 for sid in stores}
    lines = []
    for item in items:
        line = {"query": item.id, "qty": item.qty, "stores": {}}
        for sid in stores:
            res, err = results[(sid, item)]
            if err:
                line["stores"][sid] = {"error": err}
                totals[sid] = None
                continue
            in_stock = [p for p in res.products if p.in_stock is not False]
            if not in_stock:
                line["stores"][sid] = {"error": "no match in stock"}
                continue
            pick = in_stock[0]
            qty, total = _line_total(pick, item.qty)
            priced = [p for p in in_stock if p.unit_price]
            cheapest = min(priced, key=lambda p: p.unit_price) if priced else pick
            line["stores"][sid] = {"pick": {**brief(pick), "qty": qty, "total": total},
                                   "cheapest_per_unit": brief(cheapest),
                                   "candidates": [brief(p) for p in in_stock[1:candidates]]}
            if totals[sid] is not None:
                totals[sid] = round(totals[sid] + total, 2)
        lines.append(line)
    return {"totals": totals, "lines": lines,
            "note": "Totals use the best match per store; check pack sizes and the cheapest_per_unit alternative."}

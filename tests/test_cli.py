import io
import json
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout

from grocer import cli
from grocer.items import ItemSpec
from grocer.models import Cart, CartLine, Product, SearchResult, Slot
from grocer.stores.base import Store, StoreError


class FakeStore(Store):
    id = "fake"
    name = "Fake"
    calls: list = []
    delay = 0.0
    threads: set = set()

    def __init__(self, store_id="fake", fail=False):
        self.id = store_id
        self.name = store_id.title()
        self.fail = fail
        self.cart_items = {}

    def search(self, query, limit=10, offset=0, sort="relevance"):
        FakeStore.threads.add(threading.get_ident())
        time.sleep(self.delay)
        if self.fail:
            raise StoreError(f"{self.name}: down")
        FakeStore.calls.append(("search", self.id, query, limit, sort))
        return SearchResult(store=self.id, query=query, total=2, products=[
            Product(store=self.id, id=f"{self.id}-1", name=f"{query} A", price=2.0, unit_price=10.0, unit="kg",
                    in_stock=True, ean="474", nutrition=None, image="http://img/1.jpg"),
            Product(store=self.id, id=f"{self.id}-2", name=f"{query} B", price=1.5, unit_price=7.5, unit="kg", in_stock=True),
        ])

    def products(self, ids):
        return [Product(store=self.id, id=i, name=f"Product {i}", price=1.0, in_stock=True, qty_step=1) for i in ids]

    def cart_set(self, items):
        for i in items:
            if i.qty:
                self.cart_items[i.id] = i
            else:
                self.cart_items.pop(i.id, None)
        return self.cart()

    def cart(self):
        return Cart(store=self.id, lines=[CartLine(id=i.id, name=i.id, qty=i.qty, replace=i.replace) for i in self.cart_items.values()])

    def slots(self, date=None):
        return [Slot(id="s1", start="2026-11-28T08:00", end="2026-11-28T09:00", price=4.9)]


def run(argv, stores=None):
    stores = {} if stores is None else stores
    factory = lambda sid: stores.setdefault(sid, FakeStore(sid))
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = cli.main(argv, store_factory=factory, store_ids=["selver", "barbora", "rimi"])
    return code, out.getvalue(), err.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        FakeStore.calls = []
        FakeStore.delay = 0.0
        FakeStore.threads = set()

    def test_search_one_store_prints_compact_json(self):
        code, out, _ = run(["search", "piim", "-s", "selver", "-n", "5"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["store"], "selver")
        first = data["products"][0]
        self.assertEqual(first["id"], "selver-1")
        self.assertNotIn("image", first, "brief output leaves out bulky fields")
        self.assertEqual(FakeStore.calls, [("search", "selver", "piim", 5, "relevance")])

    def test_full_search_output(self):
        _, out, _ = run(["search", "piim", "-s", "selver", "--full"])
        self.assertIn("image", json.loads(out)["products"][0])

    def test_search_all_stores_runs_in_parallel_and_survives_a_failing_store(self):
        FakeStore.delay = 0.2
        stores = {"rimi": FakeStore("rimi", fail=True)}
        start = time.monotonic()
        code, out, _ = run(["search", "piim", "-s", "all"], stores)
        elapsed = time.monotonic() - start
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual([r["store"] for r in data], ["selver", "barbora", "rimi"])
        self.assertIn("down", data[2]["error"])
        self.assertLess(elapsed, 0.5)

    def test_cart_set_and_view(self):
        stores = {}
        run(["cart", "selver", "set", "A:2", "B:1:r"], stores)
        code, out, _ = run(["cart", "selver"], stores)
        lines = json.loads(out)["lines"]
        self.assertEqual([(l["id"], l["qty"], l["replace"]) for l in lines], [("A", 2.0, False), ("B", 1.0, True)])

    def test_cart_add_increments(self):
        stores = {}
        run(["cart", "selver", "set", "A:2"], stores)
        _, out, _ = run(["cart", "selver", "add", "A:1"], stores)
        self.assertEqual(json.loads(out)["lines"][0]["qty"], 3.0)

    def test_cart_add_keeps_an_existing_substitution_flag(self):
        stores = {}
        run(["cart", "selver", "set", "A:1:r"], stores)
        _, out, _ = run(["cart", "selver", "add", "A:1"], stores)
        line = json.loads(out)["lines"][0]
        self.assertEqual((line["qty"], line["replace"]), (2.0, True))

    def test_validate_uses_the_generic_implementation(self):
        _, out, _ = run(["validate", "selver", "X:2", "Y:1:r"])
        data = json.loads(out)
        self.assertEqual(data["estimated_total"], 3.0)
        self.assertEqual(data["items"], "X:2 Y:1:r")

    def test_unsupported_capability_is_a_clean_error(self):
        code, out, err = run(["favorites", "selver"])
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("does not support", err)

    def test_bad_item_spec_is_a_clean_error(self):
        code, _, err = run(["cart", "selver", "set", "A:x"])
        self.assertEqual(code, 2)
        self.assertIn("Bad quantity", err)

    def test_http_failures_are_clean_errors(self):
        from grocer.http import HttpError

        class Broken(FakeStore):
            def search(self, *a, **k):
                raise HttpError("www.rimi.ee answered HTTP 503", 503)
        code, out, err = run(["search", "piim", "-s", "rimi"], {"rimi": Broken("rimi")})
        self.assertEqual((code, out), (1, ""))
        self.assertIn("HTTP 503", err)
        self.assertNotIn("Traceback", err)

    def test_unknown_store(self):
        code, _, err = run(["search", "piim", "-s", "coop"])
        self.assertEqual(code, 2)
        self.assertIn("Unknown store", err)

    def test_compare_prices_a_list_across_stores(self):
        _, out, _ = run(["compare", "piim:2", "leib", "-s", "selver,barbora"])
        data = json.loads(out)
        self.assertEqual(set(data["totals"]), {"selver", "barbora"})
        self.assertEqual(data["totals"]["selver"], 2 * 2.0 + 2.0)
        line = data["lines"][0]
        self.assertEqual(line["query"], "piim")
        self.assertEqual(line["stores"]["selver"]["pick"]["id"], "selver-1")
        self.assertEqual(line["stores"]["selver"]["cheapest_per_unit"]["id"], "selver-2")

    def test_stores_lists_capabilities(self):
        _, out, _ = run(["stores"])
        data = json.loads(out)
        self.assertEqual([s["id"] for s in data], ["selver", "barbora", "rimi"])
        self.assertIn("search", data[0]["capabilities"])
        self.assertIn("slots", data[0]["capabilities"])

    def test_selftest_reports_each_store(self):
        stores = {"rimi": FakeStore("rimi", fail=True)}
        code, out, _ = run(["selftest", "-s", "selver,rimi"], stores)
        data = json.loads(out)
        self.assertEqual(code, 1, "a failing store makes the selftest fail")
        self.assertEqual(data["selver"]["ok"], True)
        self.assertIn("search", data["selver"]["checks"])
        self.assertEqual(data["rimi"]["ok"], False)
        self.assertIn("down", data["rimi"]["error"])

    def test_slots(self):
        _, out, _ = run(["slots", "selver"])
        self.assertEqual(json.loads(out)[0]["id"], "s1")


if __name__ == "__main__":
    unittest.main()

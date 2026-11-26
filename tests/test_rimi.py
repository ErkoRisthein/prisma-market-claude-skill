import json
import tempfile
import unittest

from grocer.config import Config, StateStore
from grocer.http import Http
from grocer.items import ItemSpec
from grocer.stores.base import AuthRequired, StoreError
from grocer.stores.rimi import RimiStore, to_product
from grocer.stores import rimi_html
from tests.fakes import FakeTransport, fixture_bytes, respond

GUEST = {"is_guest": True, "cart_is_created": False}


class CookieTransport(FakeTransport):
    def get_cookie(self, name, domain_part=""):
        return {"XSRF-TOKEN": "abc%3D%3D"}.get(name)


def make_store(t=None, logged_in=False):
    t = t or CookieTransport()
    t.on("GET", r"/users/current/config", respond({**GUEST, "is_guest": not logged_in}))
    st = StateStore(tempfile.mkdtemp(), "rimi")
    return RimiStore(http=Http(transport=t, sleep=lambda s: None), state=st, config=Config(file_values={}, environ={})), t


class RimiMappingTest(unittest.TestCase):
    def test_card_json_becomes_a_product(self):
        by_id = {c["id"]: to_product(c) for c in rimi_html.cards(fixture_bytes("rimi/search-kodujuust.html").decode())}
        card = by_id["815841"]
        self.assertEqual((card.price, card.loyalty_price, card.unit, card.sold_by_weight, card.qty_step), (5.69, 4.29, "kg", True, 1.2))
        self.assertEqual(by_id["976836"].in_stock, False)
        self.assertEqual((by_id["228404"].regular_price, by_id["228404"].discount_pct), (2.19, 23))


class RimiCatalogTest(unittest.TestCase):
    def test_search_uses_the_json_wrapped_listing(self):
        t = CookieTransport().on("GET", r"/epood/ee/otsing", fixture="rimi/search-kodujuust-xhr.json")
        store, t = make_store(t)
        res = store.search("kodujuust", limit=20, offset=20, sort="unit-price")
        self.assertEqual(len(res.products), 3)
        sent = t.requests_to("/otsing")[0]
        self.assertEqual(sent.headers["X-Requested-With"], "XMLHttpRequest")
        self.assertEqual((sent.query["query"], sent.query["currentPage"], sent.query["pageSize"]), ("kodujuust:priceunit-asc", "2", "20"))

    def test_expired_session_is_renewed_once(self):
        t = (CookieTransport().on("GET", r"/epood/ee/otsing", respond({"message": "Sessioon on aegunud"}, status=440),
                                  respond(fixture="rimi/search-kodujuust-xhr.json"))
             .on("GET", r"/api/v1/csrf-token", respond("", status=204)))
        store, t = make_store(t)
        self.assertEqual(len(store.search("kodujuust").products), 3)
        self.assertEqual(len(t.requests_to("csrf-token")), 1)

    def test_product_page(self):
        t = CookieTransport().on("GET", r"/epood/ee/tooted/p/965285", fixture="rimi/product-965285.html")
        store, _ = make_store(t)
        p = store.product("965285")
        self.assertEqual((p.name, p.price, p.in_stock, p.brand, p.origin, p.pack_size), ("Kodujuust Alma 5% 500g", 2.49, True, "Alma", "Eesti", "0.5 kg"))
        n = p.nutrition
        self.assertEqual((n.kcal, n.fat, n.saturated_fat, n.carbs, n.sugar, n.protein, n.salt), (109.0, 5.0, 3.0, 3.0, 3.0, 13.0, 1.0))
        self.assertEqual(p.ingredients, "KODUJUUST, RÕÕSK KOOR, sool")
        self.assertTrue(p.image and "MAT_965285" in p.image)

    def test_produce_without_nutrition(self):
        t = CookieTransport().on("GET", r"/epood/ee/tooted/p/270939", fixture="rimi/product-270939.html")
        store, _ = make_store(t)
        p = store.product("270939")
        self.assertIsNone(p.nutrition)
        self.assertEqual((p.sold_by_weight, p.qty_step), (True, 0.7))

    def test_categories(self):
        t = CookieTransport().on("GET", r"/content/category-tree", fixture="rimi/categories.json")
        store, _ = make_store(t)
        top = store.categories()
        self.assertTrue(top and all(c.id.startswith("SH-") for c in top))
        kids = store.categories(top[0].id)
        self.assertTrue(kids and all(c.parent == top[0].id for c in kids))

    def test_category_listing(self):
        t = CookieTransport().on("GET", r"/c/SH-11-4-20", fixture="rimi/category-SH-11-4-20-xhr.json")
        store, t = make_store(t)
        res = store.category("/epood/ee/tooted/piimatooted-munad-juust/kohupiim-kodujuust/kodujuustud/c/SH-11-4-20")
        self.assertTrue(res.products)
        self.assertIn("allCategories:SH-11-4-20", t.requests_to("/c/SH-11-4-20")[0].query["query"])

    def test_pickup_stores(self):
        t = CookieTransport().on("GET", r"/collect/stores/edit", fixture="rimi/collect-stores-tallinn.html")
        store, _ = make_store(t)
        locs = store.locations()
        self.assertEqual(len(locs), 4)
        self.assertTrue(all(l.kind == "pickup" and l.id and l.name for l in locs))


class RimiCartTest(unittest.TestCase):
    def routes(self):
        return (CookieTransport()
                .on("PUT", r"/epood/cart/change", respond([]))
                .on("PATCH", r"/epood/cart/substitute/product", respond(""))
                .on("GET", r"/epood/cart/refresh", fixture="rimi/cart-03-refresh.json")
                .on("GET", r"/epood/cart/recalculated", fixture="rimi/cart-09-recalculated-weight.json")
                .on("GET", r"/checkout/cart/categories-and-summary", fixture="rimi/cart-categories-and-summary.json"))

    def test_view(self):
        store, _ = make_store(self.routes())
        cart = store.cart()
        lines = {l.id: l for l in cart.lines}
        self.assertEqual((lines["965285"].qty, lines["965285"].total, lines["965285"].price), (3.0, 7.47, 2.49))
        self.assertEqual((lines["815841"].qty, lines["815841"].total), (1.2, 6.83))
        self.assertEqual(lines["1312259"].note, "gift")
        self.assertEqual(cart.total, 16.11)
        self.assertTrue(any("minimum" in w for w in cart.warnings))
        self.assertTrue(lines["965285"].replace)

    def test_set_sends_quantities_flags_and_csrf(self):
        store, t = make_store(self.routes())
        cart = store.cart_set([ItemSpec("965285", 3), ItemSpec("815841", 1.0, True), ItemSpec("270939", 0)])
        changes = [s.json() for s in t.requests_to("/cart/change")]
        self.assertEqual(changes, [{"_method": "put", "product": "965285", "amount": "3"},
                                   {"_method": "put", "product": "815841", "amount": "1"},
                                   {"_method": "put", "product": "270939"}])
        self.assertEqual(t.requests_to("/cart/change")[0].headers["X-XSRF-TOKEN"], "abc==")
        subs = [s.json() for s in t.requests_to("substitute/product")]
        self.assertEqual(subs, [{"_method": "patch", "product": "965285"}, {"_method": "patch", "product": "815841", "allow": "1"}])
        self.assertTrue(any("815841" in w and "1.2" in w for w in cart.warnings), "server-side snapping is reported")

    def test_weight_goods_rimi_rounded_down_are_resent_rounded_up(self):
        t = (self.routes()
             .first("GET", r"/epood/cart/recalculated", fixture="rimi/cart-09-recalculated-weight.json")
             .on("GET", r"/epood/ee/tooted/p/270939", fixture="rimi/product-270939.html"))
        store, t = make_store(t)
        store.cart_set([ItemSpec("270939", 1.5)])    # the cart fixture holds 1.4 kg: Rimi rounded 1.5 down
        amounts = [s.json().get("amount") for s in t.requests_to("/cart/change")]
        self.assertEqual(amounts, ["1.5", "2.1"])

    def test_session_is_bootstrapped_when_missing(self):
        class NoCookie(FakeTransport):
            calls = 0

            def get_cookie(self, name, domain_part=""):
                NoCookie.calls += 1
                return None if NoCookie.calls == 1 else "tok"
        t = NoCookie().on("GET", r"/api/v1/csrf-token", respond("", status=204))
        for route in self.routes().routes:
            t.routes.append(route)
        store, t = make_store(t)
        store.cart_set([ItemSpec("965285", 1)])
        self.assertEqual(len(t.requests_to("csrf-token")), 1)


class RimiSlotsTest(unittest.TestCase):
    def pickup_routes(self):
        return (CookieTransport()
                .on("GET", r"/collect/stores/edit", fixture="rimi/collect-stores-tallinn.html")
                .on("POST", r"/collect/stores/update", fixture="rimi/collect-store-update.json")
                .on("GET", r"/reserve/edit/time-slots\?date=2026-11-26", fixture="rimi/timeslots-collect-2026-11-26.html")
                .on("GET", r"/reserve/edit/time-slots", fixture="rimi/timeslots-collect-today.html")
                .on("POST", r"/reserve/time-slots/choose", respond({"reservationWizardHtml": "<div></div>", "modalType": None}))
                .on("GET", r"/api/v1/reservation", respond({"reservationWizardHtml": "<div>Tarneaeg: Nov. 26., 09:00 - 10:00 Broneering on aktiivne 59:59</div>"})))

    def make(self, t, env):
        store, t = make_store(t)
        store.config = Config(file_values=env, environ={})
        return store, t

    def test_pickup_slots(self):
        store, t = self.make(self.pickup_routes(), {"RIMI_PICKUP_STORE": "ER21"})
        slots = store.slots("2026-11-26")
        self.assertEqual(len(slots), 13)
        self.assertEqual((slots[0].id, slots[0].start, slots[0].price), ("2026-11-26:8893202704353", "2026-11-26T09:00", 0.0))
        self.assertEqual(slots[0].method, "pickup ER21")
        update = t.requests_to("collect/stores/update")[0]
        self.assertIn(b"store=ER21", update.body)
        self.assertIn(b"_token=REDACTED", update.body)

    def test_reserve(self):
        store, t = self.make(self.pickup_routes(), {"RIMI_PICKUP_STORE": "ER21"})
        res = store.reserve("2026-11-26:8893202704353")
        sent = t.requests_to("time-slots/choose")[0]
        self.assertIn(b"time_id=8893202704353", sent.body)
        self.assertEqual((res.slot_id, res.start, res.end), ("2026-11-26:8893202704353", "2026-11-26T09:00", "2026-11-26T10:00"))
        self.assertTrue(res.expires_at)

    def test_reserve_errors_are_reported(self):
        t = self.pickup_routes().first("POST", r"/reserve/time-slots/choose",
                                       respond({"errors": {"time_id": ["Valitud aeg ei ole enam saadaval"]}}, status=422))
        store, t = self.make(t, {"RIMI_PICKUP_STORE": "ER21"})
        with self.assertRaises(StoreError) as ctx:
            store.reserve("2026-11-26:8893202704353")
        self.assertIn("ei ole enam saadaval", str(ctx.exception))

    def test_order_reserves_the_slot_then_hands_over_payment(self):
        t = self.pickup_routes()
        for route in RimiCartTest().routes().routes:
            t.routes.append(route)
        store, t = self.make(t, {"RIMI_PICKUP_STORE": "ER21"})
        t.first("GET", r"/users/current/config", respond({"is_guest": False}))
        out = store.place_order([ItemSpec("965285", 3)], slot_id="2026-11-26:8893202704353")
        self.assertEqual(len(t.requests_to("time-slots/choose")), 1)
        self.assertEqual(out["reservation"]["slot_id"], "2026-11-26:8893202704353")
        self.assertEqual(out["payment"]["url"], "https://www.rimi.ee/epood/ee/checkout")

    def test_home_delivery_uses_the_saved_address_form(self):
        t = (CookieTransport()
             .on("GET", r"/reserve/home/user", fixture="rimi/home-user-address-form.html")
             .on("POST", r"/reserve/home/user", respond({"reserveNext": "/epood/ee/checkout/reserve/edit/time-slots"}))
             .on("GET", r"/reserve/edit/time-slots\?date=2026-11-26", fixture="rimi/timeslots-collect-2026-11-26.html")
             .on("GET", r"/reserve/edit/time-slots", fixture="rimi/timeslots-collect-today.html"))
        store, t = make_store(t, logged_in=True)
        slots = store.slots("2026-11-26")
        self.assertEqual(slots[0].method, "home")
        post = [s for s in t.requests_to("/reserve/home/user") if s.method == "POST"][0]
        self.assertIn(b"saved_address=1000000002", post.body)


class RimiAccountTest(unittest.TestCase):
    def test_status(self):
        t = CookieTransport().on("GET", r"/users/current/greeting", respond({"userName": "Jaan"}))
        store, _ = make_store(t, logged_in=True)
        self.assertEqual(store.auth_status(), {"store": "rimi", "logged_in": True, "name": "Jaan"})

    def test_favorites_need_login(self):
        store, _ = make_store()
        with self.assertRaises(AuthRequired):
            store.favorites()

    def test_favorites_list_add_remove(self):
        cats = {"categories": [{"code": "SH-11", "name": "Piim", "itemCount": 3, "productsUrl": "/epood/ee/Konto/minu-lemmikud/personal-products/SH-11"}]}
        page = {"productsHtml": json.loads(fixture_bytes("rimi/search-kodujuust-xhr.json"))["products"], "nextPage": None}
        t = (CookieTransport().on("GET", r"personal-products/categories", respond(cats))
             .on("GET", r"personal-products/SH-11", respond(page))
             .on("PUT", r"/epood/favorite/product/965285", respond({}))
             .on("DELETE", r"/epood/favorite/product/965285", respond({})))
        store, t = make_store(t, logged_in=True)
        expected = [c["id"] for c in rimi_html.cards(page["productsHtml"])]
        self.assertEqual([p.id for p in store.favorites()], expected)
        store.favorite_add("965285")
        store.favorite_remove("965285")
        self.assertEqual([s.method for s in t.requests_to("/favorite/product/")], ["PUT", "DELETE"])

    def test_order_hands_over_to_checkout(self):
        t = (RimiCartTest().routes())
        t.on("GET", r"/users/current/config", respond({"is_guest": False}))
        store, t = make_store(t, logged_in=True)
        out = store.place_order([ItemSpec("965285", 3)])
        self.assertEqual(out["payment"]["url"], "https://www.rimi.ee/epood/ee/checkout")


if __name__ == "__main__":
    unittest.main()

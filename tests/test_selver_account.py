import json
import tempfile
import unittest

from grocer.config import Config, StateStore
from grocer.http import Http
from grocer.items import ItemSpec
from grocer.stores.base import AuthRequired
from grocer.stores.selver import SelverStore
from tests.fakes import FakeTransport, fixture_json, respond
from tests.test_selver import ES_PRODUCT, STOCK, cart_routes

TOKENS = fixture_json("selver/tokens.json")


def make_store(t, state=None, env=None):
    st = StateStore(tempfile.mkdtemp(), "selver")
    if state:
        st.update(**state)
    return SelverStore(http=Http(transport=t, sleep=lambda s: None), state=st, config=Config(file_values=env or {}, environ={}))


class SelverAuthTest(unittest.TestCase):
    def test_login_step_watches_for_the_customer_token(self):
        step = make_store(FakeTransport()).login(print_code=True)
        self.assertIn("shop/user/current-token", step.playwright)
        self.assertIn("selver.ee", step.url)

    def test_status_checks_the_token_with_the_shop(self):
        t = FakeTransport().on("GET", r"/api/user/me", fixture="selver/user-me.json")
        status = make_store(t, state={"token": TOKENS["valid"]}).auth_status()
        self.assertTrue(status["logged_in"])
        self.assertEqual(status["name"], "Jaan Tamm")
        self.assertNotIn("email", status)

    def test_not_logged_in_without_a_token(self):
        self.assertFalse(make_store(FakeTransport()).auth_status()["logged_in"])

    def test_expired_token_is_refreshed(self):
        t = (FakeTransport().on("POST", r"/api/user/refresh", respond({"code": 200, "result": TOKENS["valid"]}))
             .on("GET", r"/api/user/me", fixture="selver/user-me.json"))
        store = make_store(t, state={"token": TOKENS["expired"], "refresh_token": "R"})
        self.assertTrue(store.auth_status()["logged_in"])
        self.assertEqual(t.requests_to("/api/user/refresh")[0].json(), {"refreshToken": "R"})
        self.assertEqual(store.state.get("token"), TOKENS["valid"])

    def test_import_switches_to_the_customer_cart(self):
        t = (FakeTransport().on("GET", r"/api/user/me", fixture="selver/user-me.json")
             .on("POST", r"/api/cart/create", respond({"code": 200, "result": "1234567"}))
             .on("GET", r"/api/cart/pull", respond({"code": 200, "result": []}))
             .on("GET", r"/api/cart/totals", fixture="selver/cart-totals.json")
             .on("GET", r"/api/ext/tkg-sales/cart/get-flags", fixture="selver/cart-flags.json"))
        store = make_store(t, state={"cart": "GUEST"})
        out = store.auth_import({"status": "logged_in", "storage": {"shop/user/current-token": json.dumps(TOKENS["valid"]),
                                                                     "shop/user/current-refresh-token": '"R"'}, "cookies": []})
        self.assertTrue(out["logged_in"])
        self.assertEqual(store.state.get("cart"), "1234567")
        create = t.requests_to("/api/cart/create")[0]
        self.assertEqual(create.query["token"], TOKENS["valid"])


class SelverAccountPriceTest(unittest.TestCase):
    """T000001325 costs 4.69; group 4 gets 4.22, group 21 gets 4.46, group 18 no discount."""

    def prices(self, group=None, logged_in=True, state=None):
        t = FakeTransport().on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json").on("GET", STOCK, fixture="selver/stock-list.json")
        if group is not None:
            t.on("GET", r"/api/user/me", respond({"code": 200, "result": {"id": 1, "group_id": group}}))
        store = make_store(t, state={"token": TOKENS["valid"], **(state or {})} if logged_in else None)
        p = {p.id: p for p in store.products(["T000001325"])}["T000001325"]
        return p.price, p.loyalty_price, t

    def test_the_accounts_own_group_decides_the_discount(self):
        self.assertEqual(self.prices(4)[:2], (4.69, 4.22))
        self.assertEqual(self.prices(21)[:2], (4.69, 4.46))

    def test_other_groups_discounts_are_not_promised(self):
        self.assertEqual(self.prices(18)[:2], (4.69, None))
        self.assertEqual(self.prices(logged_in=False)[:2], (4.69, None))

    def test_a_known_group_is_not_looked_up_again(self):
        price, loyalty, t = self.prices(state={"customer_group": 4})
        self.assertEqual((price, loyalty), (4.69, 4.22))
        self.assertEqual(t.requests_to("/api/user/me"), [])

    def test_a_failed_lookup_still_gives_prices(self):
        t = (FakeTransport().on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json").on("GET", STOCK, fixture="selver/stock-list.json")
             .on("GET", r"/api/user/me", respond({"code": 500, "result": "error"})))
        p = make_store(t, state={"token": TOKENS["valid"]}).products(["T000001325"])[0]
        self.assertIsNotNone(p.price)

    def test_status_updates_a_changed_group(self):
        t = FakeTransport().on("GET", r"/api/user/me", fixture="selver/user-me.json")
        store = make_store(t, state={"token": TOKENS["valid"], "customer_group": 21})
        store.auth_status()
        self.assertEqual(store.state.get("customer_group"), 4)


class SelverFavoritesTest(unittest.TestCase):
    def routes(self):
        return (FakeTransport().on("GET", r"/api/ext/vsf-api-multi-wishlist/wishlists", fixture="selver/wishlists.json")
                .on("GET", r"/api/user/me", fixture="selver/user-me.json")
                .on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json").on("GET", STOCK, fixture="selver/stock-list.json"))

    def test_favorites_need_login(self):
        with self.assertRaises(AuthRequired):
            make_store(self.routes()).favorites()

    def test_list_returns_products_in_wishlist_order(self):
        t = self.routes()
        favs = make_store(t, state={"token": TOKENS["valid"]}).favorites()
        self.assertEqual([f.id for f in favs], ["T000006944", "T000031660", "T000038171"])
        self.assertEqual(favs[0].name, "Vahukoor 35% laktoosivaba, TERE, 400 ml")

    def test_add(self):
        t = self.routes().on("POST", r"wishlists/products/add", respond({"code": 200, "result": True}))
        make_store(t, state={"token": TOKENS["valid"]}).favorite_add("T000009015")
        self.assertEqual(t.requests_to("products/add")[0].json(), {"wishlistId": "9545", "wishlistItems": [{"sku": "T000009015", "quantity": 1}]})

    def test_remove_uses_the_wishlist_item_id(self):
        t = self.routes().on("POST", r"wishlists/products/remove", respond({"code": 200, "result": True}))
        make_store(t, state={"token": TOKENS["valid"]}).favorite_remove("T000031660")
        self.assertEqual(t.requests_to("products/remove")[0].json(), {"wishlistId": 9545, "wishlistItemsId": ["357306"]})


class SelverOrdersTest(unittest.TestCase):
    def test_order_history(self):
        t = FakeTransport().on("GET", r"/api/user/order-history", fixture="selver/order-history.json")
        orders = make_store(t, state={"token": TOKENS["valid"]}).orders(5)
        o = orders[0]
        self.assertEqual((o.id, o.number, o.status, o.total), ("5551", "1000123456", "pending", 23.45))
        self.assertEqual([(l.id, l.qty) for l in o.lines], [("T000009015", 2.0), ("T000001325", 0.6)])
        self.assertEqual(t.sent[0].query["pageSize"], "5")

    def test_order_by_number_or_id(self):
        t = FakeTransport().on("GET", r"/api/user/order-history", fixture="selver/order-history.json")
        store = make_store(t, state={"token": TOKENS["valid"]})
        self.assertEqual(store.order("1000123456").id, "5551")
        self.assertEqual(store.order("5551").number, "1000123456")


class SelverCheckoutTest(unittest.TestCase):
    def routes(self):
        return (cart_routes(FakeTransport())
                .on("GET", r"/api/user/me", fixture="selver/user-me.json")
                .on("POST", r"/api/cart/shipping-methods", fixture="selver/shipping-methods-address.json")
                .on("POST", r"/api/ext/timeslot/reserve", respond({"code": 200, "result": {"success": True}}))
                .on("GET", r"/api/ext/timeslot/get-reservation", fixture="selver/timeslot-get-reservation.json")
                .on("POST", r"/api/cart/shipping-information", respond({"code": 200, "result": {"totals": {"grand_total": 10.89}}})))

    def test_order_needs_login(self):
        with self.assertRaises(AuthRequired):
            make_store(self.routes(), state={"cart": "1234567"}).place_order([ItemSpec("T000009015", 2)], slot_id="402:20919:2026-11-28")

    def test_order_prepares_everything_by_api_and_hands_over_payment(self):
        t = self.routes()
        store = make_store(t, state={"token": TOKENS["valid"], "cart": "1234567"}, env={"DRIVER_INFO": "3. korrus"})
        out = store.place_order([ItemSpec("T000009015", 2), ItemSpec("T000001325", 0.6, True)], slot_id="402:20919:2026-11-28")
        self.assertEqual(t.requests_to("timeslot/reserve")[0].json(), {"timeslotId": 20919, "date": "2026-11-28"})
        info = t.requests_to("shipping-information")[0].json()["addressInformation"]
        self.assertEqual((info["shipping_method_code"], info["shipping_carrier_code"]), ("timeslotshipping_402", "timeslotshipping"))
        self.assertEqual(info["shippingAddress"]["postcode"], "10148")
        self.assertEqual(info["shippingAddress"]["street"], ["Pärnu mnt 10", "42"])
        comment = [r.json() for r in t.requests_to("update-flags") if "vaimo_order_comment" in r.body.decode()]
        self.assertEqual(comment[0]["flags"]["extension_attributes"]["vaimo_order_comment"], "3. korrus")
        self.assertEqual(out["payment"]["url"], "https://www.selver.ee/checkout")
        self.assertIn("cart", out)

    def test_dry_run_changes_nothing(self):
        t = self.routes()
        store = make_store(t, state={"token": TOKENS["valid"], "cart": "1234567"})
        out = store.place_order([ItemSpec("T000009015", 2)], slot_id="402:20919:2026-11-28", dry_run=True)
        self.assertEqual([s for s in t.sent if s.method == "POST" and "_search" not in s.url], [])
        self.assertTrue(out["dry_run"])

    def test_slots_use_the_account_address_when_logged_in(self):
        t = self.routes().on("GET", r"/api/ext/timeslot/get-method-data/402/0", fixture="selver/timeslot-method-402.json")
        store = make_store(t, state={"token": TOKENS["valid"], "cart": "1234567"})     # no .env address
        self.assertTrue(store.slots())
        address = t.requests_to("shipping-methods")[0].json()["address"]
        self.assertEqual((address["postcode"], address["city"]), ("10148", "Tallinn"))

    def test_payment_methods(self):
        t = FakeTransport().on("GET", r"/api/cart/payment-methods", respond({"code": 200, "result": [{"code": "makecommerce", "title": "Pangalink"}]}))
        cards = make_store(t, state={"token": TOKENS["valid"], "cart": "1234567"}).cards()
        self.assertEqual([(c.id, c.label) for c in cards], [("makecommerce", "Pangalink")])


if __name__ == "__main__":
    unittest.main()

import tempfile
import unittest

from grocer.config import Config, StateStore
from grocer.http import Http
from grocer.items import ItemSpec
from grocer.stores.base import AuthRequired
from grocer.stores.barbora import BarboraStore
from tests.fakes import FakeTransport, respond

API = r"barbora\.ee/proxy/api"


def make_store(t, state=None, env=None, logged_in=False):
    st = StateStore(tempfile.mkdtemp(), "barbora")
    if state:
        st.update(**state)
    store = BarboraStore(http=Http(transport=t, sleep=lambda s: None), state=st, config=Config(file_values=env or {}, environ={}))
    if logged_in:
        t.on("GET", r"/proxy/api/v1/user/info", fixture="barbora/user-info.json")
    else:
        t.on("GET", r"/proxy/api/v1/user/info", respond({"message": "Unauthorized", "statusCode": 401}, status=401))
    return store


class BarboraCatalogTest(unittest.TestCase):
    def test_search(self):
        t = FakeTransport().on("GET", r"/search/constructor/search", fixture="barbora/search-kodujuust.json")
        res = make_store(t).search("kodujuust", limit=5)
        self.assertEqual(res.total, 28)
        p = res.products[0]
        self.assertEqual((p.id, p.name, p.brand, p.price), ("000000000000917431", "Kodujuust ALMA 5%,380g", "ALMA", 1.85))
        self.assertEqual((p.unit_price, p.unit), (4.87, "kg"))
        self.assertEqual(p.url, "https://barbora.ee/p/kodujuust-alma-5-proc-380-g")
        self.assertTrue(p.image.endswith("_m.png"))
        self.assertTrue(p.in_stock)
        self.assertEqual((p.qty_step, p.sold_by_weight), (1.0, False))
        q = t.sent[0].query
        self.assertEqual((q["SearchText"], q["Limit"], q["Offset"]), ("kodujuust", "5", "0"))
        self.assertNotIn("Ordering", q)

    def test_loyalty_card_promotion(self):
        t = FakeTransport().on("GET", r"/search/constructor/search", fixture="barbora/search-kodujuust.json")
        promo = [p for p in make_store(t).search("kodujuust").products if p.loyalty_price][0]
        self.assertEqual((promo.price, promo.loyalty_price), (1.99, 1.59))

    def test_sort_maps_to_barbora_ordering(self):
        t = FakeTransport().on("GET", r"/search/constructor/search", fixture="barbora/search-kodujuust-priceAsc.json")
        make_store(t).search("kodujuust", sort="unit-price")
        self.assertEqual(t.sent[0].query["Ordering"], "comparativePriceAsc")

    def test_product_detail_has_nutrition_and_clean_ingredients(self):
        t = FakeTransport().on("GET", r"/product/000000000000917431", fixture="barbora/product-000000000000917431.json")
        p = make_store(t).product("917431")
        self.assertEqual(p.id, "000000000000917431")
        n = p.nutrition
        self.assertEqual((n.kcal, n.protein, n.carbs, n.sugar, n.fat, n.saturated_fat, n.salt), (105.0, 12.5, 2.6, 2.6, 5.0, 3.3, 1.0))
        self.assertEqual(p.ingredients, "KODUJUUST, RÕÕSK KOOR, sool")
        self.assertEqual(p.origin, "Eesti")
        self.assertEqual(p.pack_size, "380 g")

    def test_products_are_fetched_in_parallel_and_missing_ones_skipped(self):
        t = (FakeTransport().on("GET", r"/product/000000000000917431", fixture="barbora/product-000000000000917431.json")
             .on("GET", r"/product/000000000001200695", fixture="barbora/product-000000000001200695.json")
             .on("GET", r"/product/000000000000000001", respond({"message": "Not found"}, status=404)))
        prods = make_store(t).products(["000000000000917431", "1", "1200695"])
        self.assertEqual([p.id for p in prods], ["000000000000917431", "000000000001200695"])

    def test_categories_top_and_children(self):
        t = FakeTransport().on("GET", r"/categories/tree", fixture="barbora/categories.json")
        store = make_store(t)
        top = store.categories()
        self.assertEqual(top[0].name, "Köögiviljad, puuviljad")
        self.assertEqual(top[0].slug, "c/500B/koogiviljad-puuviljad")
        kids = store.categories("500B")
        self.assertEqual(kids[0].slug, "c/1VV2/koogiviljad-puuviljad/puuviljad-ja-marjad")
        self.assertEqual(len(t.requests_to("categories/tree")), 1, "the 420 KB tree is fetched once and cached")

    def test_category_listing_by_url_or_short_id(self):
        t = FakeTransport().on("GET", r"/inventory/category/2KA9", fixture="barbora/category-2KA9-kodujuustud.json")
        res = make_store(t).category("c/2KA9/piimatooted-ja-munad/kohupiimatooted/kodujuustud", limit=5, offset=0)
        self.assertEqual(res.total, 22)
        self.assertEqual(len(res.products), 5)


class BarboraGuestCartTest(unittest.TestCase):
    """Without login the cart lives in the state file and is priced by Barbora's stateless guest-cart endpoint."""

    def test_set_and_price(self):
        t = FakeTransport().on("POST", r"/proxy/api/v1/guest-cart", fixture="barbora/guest-cart-response.json")
        store = make_store(t)
        cart = store.cart_set([ItemSpec("917431", 2, True), ItemSpec("000000000001126360", 1)])
        body = t.sent[-1].json()
        self.assertEqual(body["items"], [{"id": "000000000000917431", "quantity": 2.0, "substitutesAllowed": True},
                                         {"id": "000000000001126360", "quantity": 1.0, "substitutesAllowed": False}])
        self.assertEqual(cart.total, 8.73)
        self.assertEqual(cart.fees, {"packaging": 1.69, "small_cart": 1.49})
        self.assertEqual([(l.id, l.qty, l.total, l.replace) for l in cart.lines],
                         [("000000000000917431", 2.0, 3.7, True), ("000000000001126360", 1.0, 1.85, False)])
        self.assertTrue(any("19.99" in w for w in cart.warnings), "minimum order is reported")

    def test_empty_cart_has_no_fees_or_warnings(self):
        empty = {"items": [], "substitutesStatus": "fullyEnabled", "summary": {"prices": {"totalPrice": 0.0, "packagingFee": 1.69,
                 "smallCartFee": 1.49}, "progressBar": {"currentProductSum": 0, "minimalSumToMakeOrder": 19.99}}}
        t = FakeTransport().on("GET", r"/proxy/api/v1/cart$", respond(empty))
        cart = make_store(t, logged_in=True).cart()
        self.assertEqual((cart.lines, cart.fees, cart.warnings), ([], {}, []))

    def test_remove_from_guest_cart(self):
        t = FakeTransport().on("POST", r"/proxy/api/v1/guest-cart", fixture="barbora/guest-cart-response.json")
        store = make_store(t, state={"guest_items": [{"id": "000000000000917431", "quantity": 2, "substitutesAllowed": False}]})
        store.cart_set([ItemSpec("917431", 0)])
        self.assertEqual(store.state.get("guest_items"), [])


class BarboraAccountCartTest(unittest.TestCase):
    def cart_payload(self):
        from tests.fakes import fixture_json
        return fixture_json("barbora/guest-cart-response.json")

    def test_logged_in_cart_uses_the_server_cart(self):
        t = FakeTransport().on("GET", r"/proxy/api/v1/cart$", respond(self.cart_payload()))
        cart = make_store(t, logged_in=True).cart()
        self.assertEqual(len(cart.lines), 2)
        self.assertEqual(cart.url, "https://barbora.ee/cart")

    def test_add_with_a_short_id_increments_the_existing_line(self):
        t = (FakeTransport().on("GET", r"/proxy/api/v1/cart$", respond(self.cart_payload()))
             .on("PATCH", r"/proxy/api/v1/cart/item/", respond({})))
        make_store(t, logged_in=True).cart_add([ItemSpec("917431", 1)])
        patch = t.requests_to("cart/item/000000000000917431")[0].json()
        self.assertEqual(patch, {"quantity": 3.0, "substitutesAllowed": True}, "2 in the cart + 1, flag kept")

    def test_replace_with_short_ids_does_not_churn_existing_lines(self):
        t = (FakeTransport().on("GET", r"/proxy/api/v1/cart$", respond(self.cart_payload()))
             .on("PATCH", r"/proxy/api/v1/cart/item/", respond({}))
             .on("DELETE", r"/proxy/api/v1/cart/item/", respond({})))
        make_store(t, logged_in=True).cart_replace([ItemSpec("917431", 2, True)])
        deleted = [s.path for s in t.sent if s.method == "DELETE"]
        self.assertEqual(deleted, ["/proxy/api/v1/cart/item/000000000001126360"])

    def test_set_adds_patches_and_deletes(self):
        t = (FakeTransport().on("GET", r"/proxy/api/v1/cart$", respond(self.cart_payload()))
             .on("POST", r"/proxy/api/v1/cart/item$", respond({}))
             .on("PATCH", r"/proxy/api/v1/cart/item/", respond({}))
             .on("DELETE", r"/proxy/api/v1/cart/item/", respond({})))
        make_store(t, logged_in=True).cart_set([ItemSpec("917431", 3, True), ItemSpec("1126360", 0), ItemSpec("555", 1)])
        patch = t.requests_to("cart/item/000000000000917431")[0]
        self.assertEqual((patch.method, patch.json()), ("PATCH", {"quantity": 3.0, "substitutesAllowed": True}))
        self.assertEqual(t.requests_to("cart/item/000000000001126360")[0].method, "DELETE")
        add = [s for s in t.sent if s.method == "POST" and s.path.endswith("/cart/item")][0]
        self.assertEqual(add.json(), {"id": "000000000000000555", "quantity": 1.0})
        sub = [s for s in t.requests_to("cart/item/000000000000000555") if s.method == "PATCH"][0]
        self.assertEqual(sub.json(), {"substitutesAllowed": False})

    def test_status(self):
        status = make_store(FakeTransport(), logged_in=True).auth_status()
        self.assertEqual((status["logged_in"], status["name"]), (True, "Jaan Tamm"))

    def test_slots_and_reserve(self):
        t = (FakeTransport().on("GET", r"/proxy/api/v1/timeslot$", fixture="barbora/timeslot-grid.json")
             .on("POST", r"/proxy/api/v2/timeslot/reserve", respond({"reservationExpiration": 1799,
                                                                     "selected": {"id": "569bc637-bb1e-45f1-9c6b-4d1184cdd36d", "dayId": "2026-11-26"}})))
        store = make_store(t, logged_in=True)
        slots = store.slots()
        self.assertEqual([(s.id, s.start, s.end, s.price) for s in slots][0],
                         ("2026-11-26:569bc637-bb1e-45f1-9c6b-4d1184cdd36d", "2026-11-26T10:00", "2026-11-26T11:00", 2.99))
        self.assertEqual(len(slots), 2)
        res = store.reserve(slots[0].id)
        self.assertRegex(res.expires_at or "", r"^\d{4}-\d\d-\d\dT", "seconds-left become a timestamp")
        self.assertEqual(t.requests_to("timeslot/reserve")[0].json(),
                         {"dayId": "2026-11-26", "timeslotId": "569bc637-bb1e-45f1-9c6b-4d1184cdd36d", "forceChange": False})

    def test_payment_methods_include_card_on_delivery(self):
        t = FakeTransport().on("GET", r"/payments/methods$", fixture="barbora/payments-methods.json")
        ids = [c.id for c in make_store(t, logged_in=True).cards()]
        self.assertIn("card-on-delivery", ids)
        self.assertIn("card", ids)
        self.assertIn("bank:HABAEE2X", ids)

    def order_routes(self):
        return (FakeTransport().on("GET", r"/proxy/api/v1/cart$", respond(self.cart_payload()))
                .on("POST", r"/proxy/api/v1/cart/item$", respond({}))
                .on("PATCH", r"/proxy/api/v1/cart/item/", respond({}))
                .on("DELETE", r"/proxy/api/v1/cart/item/", respond({}))
                .on("POST", r"/proxy/api/v2/timeslot/reserve", respond({"selected": {"id": "569bc637"}}))
                .on("POST", r"/proxy/api/v1/cart/submit", respond({"orderId": "ORD-1", "additionId": None, "price": 23.45}))
                .on("POST", r"/proxy/api/v1/payments/barbora/initiate", respond({})))

    def test_card_on_delivery_order_goes_fully_over_the_api(self):
        t = self.order_routes()
        out = make_store(t, logged_in=True).place_order([ItemSpec("917431", 2)], slot_id="2026-11-26:569bc637", payment="card-on-delivery")
        submit = t.requests_to("cart/submit")[0].json()
        self.assertEqual(submit, {"paymentMethodInformation": {"paymentReference": "CARDONDELIVERY", "provider": "BARBORA",
                                                               "name": "CARDONDELIVERY", "isInvoiceRequired": False},
                                  "agreeWithTermsAndConditions": True})
        self.assertEqual(t.requests_to("barbora/initiate")[0].json(),
                         {"orderId": "ORD-1", "additionId": None, "amount": 23.45, "currency": "EUR", "type": "CARD",
                          "method": "cardOnDelivery", "isInvoiceRequired": False})
        self.assertEqual((out["order"]["id"], out["order"]["total"]), ("ORD-1", 23.45))
        self.assertNotIn("payment", out)

    def test_other_payments_hand_over_to_the_browser_before_submitting(self):
        t = self.order_routes()
        out = make_store(t, logged_in=True).place_order([ItemSpec("917431", 2)], slot_id="2026-11-26:569bc637")
        self.assertEqual(t.requests_to("cart/submit"), [], "nothing is submitted without card-on-delivery")
        self.assertEqual(out["payment"]["url"], "https://barbora.ee/checkout")

    def test_account_features_need_login(self):
        t = FakeTransport().on("GET", r"/proxy/api/v1/user/info", respond({"message": "Unauthorized", "statusCode": 401}, status=401))
        with self.assertRaises(AuthRequired):
            make_store(t).slots()

    def test_order_history(self):
        orders = {"items": [{"id": "B-1", "orderStatus": "Delivered", "amount": 54.3, "deliveryDate": "2026-11-20",
                             "timeslotPeriodFrom": "2026-11-20T16:00:00", "timeslotPeriodTo": "2026-11-20T17:00:00"}], "count": 1}
        t = FakeTransport().on("GET", r"/proxy/api/v1/order\?", respond(orders))
        o = make_store(t, logged_in=True).orders(5)[0]
        self.assertEqual((o.id, o.status, o.total, o.delivery_start), ("B-1", "Delivered", 54.3, "2026-11-20T16:00:00"))

    def test_order_detail_skips_the_packaging_fee_line(self):
        info = {"id": "B-1", "orderStatus": "Delivered", "amount": 54.3, "items": [
            {"id": "000000000000917431", "name": "Kodujuust", "price": 1.85, "quantity": 2},
            {"id": "000000000000009170", "name": "E-kaubanduse pakenditeenuste tasu", "price": 1.69, "quantity": 1}]}
        t = FakeTransport().on("GET", r"/order/B-1/information", respond(info))
        o = make_store(t, logged_in=True).order("B-1")
        self.assertEqual([l.id for l in o.lines], ["000000000000917431"])

    def test_favorites(self):
        summary = {"items": [{"id": "OTHER", "name": "Pidu", "itemCount": 3, "isFavorite": False, "sharedCartId": None},
                             {"id": "FAV", "name": "Lemmikud", "itemCount": 5, "isFavorite": True, "sharedCartId": None}]}
        t = (FakeTransport().on("GET", r"/saved-cart/summary", respond(summary))
             .on("GET", r"/saved-cart/FAV/item", fixture="barbora/search-kodujuust.json")
             .on("POST", r"/saved-cart/favorite/item", respond({}))
             .on("PATCH", r"/saved-cart-item/.*/membership", respond({})))
        store = make_store(t, logged_in=True)
        self.assertEqual(store.favorites()[0].id, "000000000000917431")
        store.favorite_add("917431")
        self.assertEqual(t.requests_to("favorite/item")[0].json(), {"id": "000000000000917431"})
        store.favorite_remove("917431")
        self.assertEqual(t.requests_to("membership")[0].json(), {"addToSavedCartIds": [], "removeFromSavedCartIds": ["FAV"]})


if __name__ == "__main__":
    unittest.main()

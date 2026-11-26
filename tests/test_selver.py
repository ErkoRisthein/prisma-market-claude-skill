import tempfile
import unittest

from grocer.config import Config, StateStore
from grocer.http import Http
from grocer.items import ItemSpec
from grocer.stores.base import StoreError
from grocer.stores.selver import SelverStore
from tests.fakes import FakeTransport, respond

KLEVU = r"ksearchnet\.com/cs/v2/search"
ES_PRODUCT = r"/api/catalog/vue_storefront_catalog_et/product/_search"
ES_CATEGORY = r"/api/catalog/vue_storefront_catalog_et/category/_search"
STOCK = r"/api/stock/list"


def make_store(t: FakeTransport, env: dict | None = None, state: dict | None = None):
    tmp = tempfile.mkdtemp()
    st = StateStore(tmp, "selver")
    if state:
        st.update(**state)
    cfg = Config(file_values=env or {}, environ={})
    return SelverStore(http=Http(transport=t, sleep=lambda s: None), state=st, config=cfg)


def catalog_routes(t: FakeTransport) -> FakeTransport:
    return (t.on("POST", KLEVU, fixture="selver/klevu-kodujuust.json")
             .on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json")
             .on("GET", STOCK, fixture="selver/stock-list.json"))


class SelverSearchTest(unittest.TestCase):
    def test_search_keeps_klevu_ranking_and_adds_catalog_details(self):
        t = catalog_routes(FakeTransport())
        res = make_store(t).search("kodujuust", limit=4)
        self.assertEqual(res.total, 85)
        self.assertEqual([p.id for p in res.products], ["T000009015", "T000032103", "T000025609", "T000009012"])
        p = res.products[0]
        self.assertEqual(p.name, "Kodujuust 5%, ALMA, 200 g")
        self.assertEqual(p.brand, "ALMA")
        self.assertEqual(p.ean, "4740125633139")
        self.assertEqual(p.unit, "kg")
        self.assertEqual(p.pack_size, "200 g")
        self.assertTrue(p.in_stock)
        self.assertEqual(p.url, "https://www.selver.ee/kodujuust-5-alma-200-g")
        self.assertTrue(p.image.startswith("https://www.selver.ee/img/800/800/resize/"))
        self.assertIsNotNone(p.nutrition.kcal)
        self.assertIsNotNone(p.nutrition.protein)
        self.assertNotIn("<bold>", p.ingredients)
        self.assertFalse(p.sold_by_weight)

    def test_partnerkaart_price_is_reported_as_loyalty_price(self):
        t = catalog_routes(FakeTransport())
        p = {p.id: p for p in make_store(t).search("kodujuust").products}["T000009015"]
        self.assertEqual(p.price, 1.34)
        self.assertEqual(p.loyalty_price, 1.09)

    def test_prices_come_from_the_group_price_list_when_computed_fields_are_blank(self):
        # The catalogue proxy blanks final_price_incl_tax when `_source` limits the fields.
        t = FakeTransport().on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json").on("GET", STOCK, fixture="selver/stock-list.json")
        prices = {p.id: p.price for p in make_store(t).products(["T000009015", "T000001325"])}
        self.assertEqual(prices, {"T000009015": 1.34, "T000001325": 4.69})

    def test_requests_are_shaped_for_speed(self):
        t = catalog_routes(FakeTransport())
        make_store(t).search("kodujuust", limit=4, sort="price")
        klevu = t.requests_to("ksearchnet")[0].json()
        settings = klevu["recordQueries"][0]["settings"]
        self.assertEqual(settings["query"]["term"], "kodujuust")
        self.assertEqual(settings["limit"], 4)
        self.assertEqual(settings["sort"], "PRICE_ASC")
        es = t.requests_to("product/_search")[0].json()
        self.assertIn("_source", es, "hydration must ask only for the fields it uses")
        self.assertIn(",", t.requests_to("stock/list")[0].url, "stock SKUs need literal commas")

    def test_weight_goods(self):
        t = (FakeTransport().on("POST", KLEVU, fixture="selver/klevu-kurk.json")
             .on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json")
             .on("GET", STOCK, fixture="selver/stock-list.json"))
        kurk = {p.id: p for p in make_store(t).search("kurk").products}["T000001325"]
        self.assertTrue(kurk.sold_by_weight)
        self.assertEqual(kurk.qty_step, 0.3)
        self.assertEqual(kurk.unit, "kg")

    def test_falls_back_to_catalog_search_when_klevu_is_down(self):
        t = (FakeTransport().on("POST", KLEVU, respond({}, status=500))
             .on("GET", ES_PRODUCT, fixture="selver/es-hydrate.json")
             .on("GET", STOCK, fixture="selver/stock-list.json"))
        res = make_store(t).search("kodujuust")
        self.assertEqual(len(res.products), 6)

    def test_unit_price_sort_is_applied_locally(self):
        t = catalog_routes(FakeTransport())
        res = make_store(t).search("kodujuust", sort="unit-price")
        prices = [p.unit_price for p in res.products if p.unit_price is not None]
        self.assertEqual(prices, sorted(prices))


class SelverProductTest(unittest.TestCase):
    def test_products_by_sku(self):
        t = FakeTransport().on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json").on("GET", STOCK, fixture="selver/stock-list.json")
        prods = make_store(t).products(["T000009015", "T000001325"])
        self.assertEqual([p.id for p in prods], ["T000009015", "T000001325"])
        self.assertEqual(t.requests_to("product/_search")[0].json()["query"]["bool"]["should"][0], {"terms": {"sku": ["T000009015", "T000001325"]}})

    def test_products_by_ean_are_found_too(self):
        t = FakeTransport().on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json").on("GET", STOCK, fixture="selver/stock-list.json")
        prods = make_store(t).products(["4740125633139"])
        self.assertEqual([p.id for p in prods], ["T000009015"])

    def test_images(self):
        t = FakeTransport().on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json").on("GET", STOCK, fixture="selver/stock-list.json")
        urls = make_store(t).images("T000009015")
        self.assertTrue(urls and all(u.startswith("https://www.selver.ee/img/") for u in urls))


class SelverCategoryTest(unittest.TestCase):
    def test_root_categories_skip_hidden_ones(self):
        t = FakeTransport().on("POST", ES_CATEGORY, fixture="selver/categories-root.json")
        cats = make_store(t).categories()
        slugs = [c.slug for c in cats]
        self.assertIn("piimatooted-munad-void", slugs)
        self.assertNotIn("kampaania", slugs)
        self.assertNotIn("fb", slugs)

    def test_children_by_slug(self):
        piimatooted = {"hits": {"hits": [{"_source": {"id": 233, "name": "Piimatooted", "slug": "piimatooted-munad-void",
                                                      "url_path": "piimatooted-munad-void", "children_count": 7}}]}}
        t = FakeTransport().on("POST", ES_CATEGORY, respond(piimatooted), respond(fixture="selver/categories-233.json"))
        cats = make_store(t).categories("piimatooted-munad-void")
        self.assertEqual([c.name for c in cats][:2], ["Piimad, koored", "Kohupiimad, kodujuustud"])
        self.assertEqual(cats[1].slug, "piimatooted-munad-void/kohupiimad-kodujuustud")

    def test_category_products_with_total_and_paging(self):
        t = (FakeTransport().on("POST", ES_CATEGORY, respond({"hits": {"hits": [{"_source": {"id": 235, "name": "Kohupiimad, kodujuustud", "slug": "kohupiimad-kodujuustud", "url_path": "piimatooted-munad-void/kohupiimad-kodujuustud"}}]}}))
             .on("POST", ES_PRODUCT, fixture="selver/es-category-235.json")
             .on("GET", STOCK, respond({"code": 200, "result": []})))
        res = make_store(t).category("piimatooted-munad-void/kohupiimad-kodujuustud", limit=2, offset=10)
        self.assertEqual(res.total, 85)
        self.assertEqual(len(res.products), 2)
        body = t.requests_to("product/_search")[0].json()
        self.assertEqual((body["size"], body["from"]), (2, 10))


def cart_routes(t: FakeTransport) -> FakeTransport:
    return (t.on("POST", r"/api/cart/create", fixture="selver/cart-create.json")
             .on("GET", r"/api/cart/pull", fixture="selver/cart-pull.json")
             .on("POST", r"/api/ext/tkg-sales/cart/add-cart-items", fixture="selver/cart-add-items.json")
             .on("POST", r"/api/cart/update", fixture="selver/cart-update.json")
             .on("POST", r"/api/cart/delete", fixture="selver/cart-delete.json")
             .on("POST", r"/api/ext/tkg-sales/cart/update-flags", fixture="selver/cart-update-flags.json")
             .on("GET", r"/api/ext/tkg-sales/cart/get-flags", fixture="selver/cart-flags.json")
             .on("GET", r"/api/cart/totals", fixture="selver/cart-totals.json")
             .on("POST", ES_PRODUCT, fixture="selver/es-hydrate.json")
             .on("GET", STOCK, fixture="selver/stock-list.json"))


class SelverCartTest(unittest.TestCase):
    def test_view_cart_uses_totals_for_real_prices(self):
        t = cart_routes(FakeTransport())
        cart = make_store(t, state={"cart": "TOKEN"}).cart()
        self.assertEqual(cart.total, 5.99)
        self.assertEqual(cart.fees, {"packaging": 0.5})
        self.assertEqual({l.id for l in cart.lines}, {"T000009015", "T000001325"})
        self.assertTrue(all(l.total is not None for l in cart.lines))

    def test_set_creates_a_cart_when_none_exists_and_adds_new_lines(self):
        t = cart_routes(FakeTransport()).first("GET", r"/api/cart/pull", respond({"code": 200, "result": []}), respond(fixture="selver/cart-pull.json"))
        store = make_store(t)
        store.cart_set([ItemSpec("T000009015", 2), ItemSpec("T000001325", 0.6, True)])
        self.assertEqual(store.state.get("cart"), "vvZBcXEGDeQX8Y42XYUDE5ngrHs7GAwB")
        added = t.requests_to("add-cart-items")[0].json()
        self.assertEqual(added["cartItems"], [{"sku": "T000009015", "qty": 2}, {"sku": "T000001325", "qty": 0.6}])

    def test_items_can_be_given_by_ean(self):
        t = cart_routes(FakeTransport())
        cart = make_store(t, state={"cart": "TOKEN"}).cart_set([ItemSpec("4740572004353", 1)])
        self.assertEqual(t.requests_to("add-cart-items")[0].json()["cartItems"], [{"sku": "T000032103", "qty": 1}])
        self.assertFalse([w for w in cart.warnings if "not found" in w])

    def test_existing_lines_are_set_and_zero_removes(self):
        t = cart_routes(FakeTransport())
        make_store(t, state={"cart": "TOKEN"}).cart_set([ItemSpec("T000009015", 3), ItemSpec("T000001325", 0)])
        upd = t.requests_to("/api/cart/update")[0].json()["cartItem"]
        self.assertEqual((upd["item_id"], upd["qty"]), (109421078, 3))
        self.assertEqual(t.requests_to("/api/cart/delete")[0].json(), {"cartItem": {"item_id": 109421079}})

    def test_substitution_flags_default_to_do_not_replace(self):
        t = cart_routes(FakeTransport())
        make_store(t, state={"cart": "TOKEN"}).cart_set([ItemSpec("T000009015", 2), ItemSpec("T000001325", 0.6, True)])
        flags = t.requests_to("update-flags")[-1].json()["flags"]
        self.assertEqual(flags["extension_attributes"], {"tkg_all_do_not_replace": 0}, "Selver answers 500 without it")
        by_id = {i["item_id"]: i["extension_attributes"]["tkg_do_not_replace"] for i in flags["items"]}
        self.assertEqual(by_id, {109421078: 1, 109421079: 0})

    def test_weight_quantities_are_snapped_to_the_step(self):
        t = cart_routes(FakeTransport())
        cart = make_store(t, state={"cart": "TOKEN"}).cart_set([ItemSpec("T000001325", 0.8)])
        upd = t.requests_to("/api/cart/update")[0].json()["cartItem"]
        self.assertEqual(upd["qty"], 0.9)
        self.assertTrue(any("0.9" in w for w in cart.warnings))

    def test_expired_cart_is_recreated(self):
        t = cart_routes(FakeTransport()).first("GET", r"/api/cart/pull", respond(fixture="selver/cart-pull-expired.json", status=404),
                                               respond({"code": 200, "result": []}), respond(fixture="selver/cart-pull.json"))
        store = make_store(t, state={"cart": "OLD"})
        cart = store.cart_set([ItemSpec("T000009015", 2)])
        self.assertEqual(store.state.get("cart"), "vvZBcXEGDeQX8Y42XYUDE5ngrHs7GAwB")
        self.assertTrue(any("new cart" in w for w in cart.warnings))

    def test_store_errors_are_surfaced(self):
        t = cart_routes(FakeTransport()).first("POST", r"/api/cart/update", respond(fixture="selver/cart-update-step-error.json", status=400))
        with self.assertRaises(StoreError) as ctx:
            make_store(t, state={"cart": "TOKEN"}).cart_set([ItemSpec("T000009015", 3)])
        self.assertIn("Toote samm", str(ctx.exception))

    def test_share_link(self):
        t = FakeTransport().on("POST", r"share-cart/generate", fixture="selver/share-cart.json")
        url = make_store(t, state={"cart": "TOKEN"}).cart_share()
        self.assertTrue(url.startswith("https://www.selver.ee/cart/restore-share/MzozOk"))
        self.assertEqual(t.sent[0].json(), {"guestMaskedCartId": "TOKEN"})


class SelverDeliveryTest(unittest.TestCase):
    def routes(self):
        return (cart_routes(FakeTransport())
                .on("POST", r"/api/cart/shipping-methods", fixture="selver/shipping-methods-address.json")
                .on("GET", r"/api/ext/timeslot/get-method-data/402/0", fixture="selver/timeslot-method-402.json")
                .on("GET", r"is-postcode-valid", respond({"code": 200, "result": True})))

    def test_slots_for_the_profile_address(self):
        t = self.routes()
        store = make_store(t, env={"DELIVERY_ADDRESS": "Pärnu mnt 10, 10148 Tallinn"}, state={"cart": "TOKEN"})
        slots = store.slots()
        self.assertTrue(slots)
        s = slots[0]
        self.assertEqual(s.id, "402:20919:2026-11-28")
        self.assertEqual((s.start, s.end), ("2026-11-28T08:00", "2026-11-28T09:00"))
        self.assertEqual(s.price, 4.9)
        self.assertEqual(s.method, "Tellin kauba kulleriga (TALLINN)")
        sm = t.requests_to("shipping-methods")[0].json()["address"]
        self.assertEqual((sm["postcode"], sm["city"]), ("10148", "Tallinn"))

    def test_slots_for_one_day(self):
        t = self.routes()
        store = make_store(t, env={"DELIVERY_ADDRESS": "Pärnu mnt 10, 10148 Tallinn"}, state={"cart": "TOKEN"})
        self.assertTrue(all(s.start.startswith("2026-11-29") for s in store.slots("2026-11-29")))

    def test_pickup_point_slots(self):
        t = (FakeTransport().on("POST", r"/api/cart/shipping-methods", fixture="selver/shipping-methods.json")
             .on("GET", r"/api/ext/timeslot/get-method-data/430/0", fixture="selver/timeslot-method-430.json"))
        store = make_store(t, env={"SELVER_PICKUP_POINT": "430"}, state={"cart": "TOKEN"})
        slots = store.slots()
        self.assertTrue(slots and all(s.id.startswith("430:") for s in slots))
        self.assertEqual(slots[0].price, 1.5)
        self.assertEqual(slots[0].method, "pickup: Rocca al Mare drive-in")
        self.assertEqual(t.requests_to("get-method-data/402"), [], "no courier lookup when picking up")

    def test_pickup_locations(self):
        t = FakeTransport().on("POST", r"/api/cart/create", fixture="selver/cart-create.json").on("POST", r"/api/cart/shipping-methods", fixture="selver/shipping-methods.json")
        locs = make_store(t).locations()
        by_id = {l.id: l for l in locs}
        self.assertEqual(by_id["430"].name, "Rocca al Mare drive-in")
        self.assertEqual(by_id["430"].address, "Paldiski mnt 102, 13522 Tallinn")
        self.assertEqual(by_id["38"].name, "Anne Selver")
        self.assertTrue(all(l.kind == "pickup" for l in locs))
        self.assertTrue(all("<" not in l.name for l in locs))

    def test_reserve(self):
        t = (self.routes().on("POST", r"/api/ext/timeslot/reserve", respond({"code": 200, "result": {"success": True}}))
             .on("GET", r"/api/ext/timeslot/get-reservation", fixture="selver/timeslot-get-reservation.json"))
        store = make_store(t, state={"cart": "TOKEN"})
        res = store.reserve("402:20919:2026-11-28")
        self.assertEqual(t.requests_to("timeslot/reserve")[0].json(), {"timeslotId": 20919, "date": "2026-11-28"})
        self.assertEqual((res.slot_id, res.start, res.end), ("402:20919:2026-11-28", "2026-11-28T08:00", "2026-11-28T09:00"))
        self.assertTrue(res.expires_at.startswith("2026-11-25T"))
        self.assertEqual(store.state.get("slot"), "402:20919:2026-11-28")


if __name__ == "__main__":
    unittest.main()

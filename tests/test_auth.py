import json
import os
import tempfile
import unittest

from grocer.auth import BrowserLogin, login_step, import_session
from grocer.config import StateStore
from grocer.http import UrllibTransport


class LoginStepTest(unittest.TestCase):
    def setUp(self):
        self.login = BrowserLogin(
            url="https://shop.example/login",
            logged_in_js="!!localStorage.getItem('user-token')",
            storage_keys=["user-token", "refresh-token"],
            cookie_urls=["https://shop.example"],
            cookie_names=["SESSION"],
        )

    def test_step_explains_and_carries_playwright_code(self):
        step = login_step("shop", "Shop", self.login)
        self.assertIn("browser_run_code", step.why)
        self.assertIn("groceries auth shop import", step.next)
        code = step.playwright
        self.assertTrue(code.startswith("async (page) =>"))
        self.assertIn("https://shop.example/login", code)
        self.assertIn("!!localStorage.getItem('user-token')", code)
        self.assertIn('["user-token", "refresh-token"]', code)
        self.assertIn("page.context().cookies", code, "httpOnly session cookies are only readable via Playwright")

    def test_does_not_reload_a_login_in_progress(self):
        login = BrowserLogin(url="https://www.shop.example/", logged_in_js="1", stay_on_hosts=["shop.example", "sso.example.net"])
        code = login_step("shop", "Shop", login).playwright
        self.assertIn('["shop.example", "sso.example.net"]', code)
        self.assertIn("if (!stay.some(", code, "navigate only when the page is elsewhere")

    def test_no_cookie_urls_means_no_cookies(self):
        login = BrowserLogin(url="https://www.shop.example/", logged_in_js="1", storage_keys=["t"])
        code = login_step("shop", "Shop", login).playwright
        self.assertNotIn("cookies([])", code, "cookies([]) would return every site's cookies")

    def test_code_never_fills_credentials(self):
        code = login_step("shop", "Shop", self.login).playwright
        for forbidden in ("fill(", "type(", "PERSONAL_CODE", "password"):
            self.assertNotIn(forbidden, code)


class ImportSessionTest(unittest.TestCase):
    def test_storage_values_go_to_state_and_cookies_to_the_jar(self):
        with tempfile.TemporaryDirectory() as d:
            state = StateStore(d, "shop")
            transport = UrllibTransport(state.cookie_path)
            result = {
                "status": "logged_in",
                "storage": {"user-token": '"abc.def.ghi"', "refresh-token": "r1"},
                "cookies": [{"name": "SESSION", "value": "s1", "domain": ".shop.example", "path": "/",
                             "expires": 1999999999, "httpOnly": True, "secure": True}],
            }
            out = import_session(state, transport, result, storage_map={"user-token": "token", "refresh-token": "refresh_token"})
            self.assertEqual(out, {"store": "shop", "logged_in": True, "saved": ["token", "refresh_token"], "cookies": 1})
            self.assertEqual(state.get("token"), "abc.def.ghi", "JSON-quoted localStorage values are unwrapped")
            self.assertEqual(state.get("refresh_token"), "r1")
            self.assertEqual(UrllibTransport(state.cookie_path).get_cookie("SESSION"), "s1", "cookies persist to disk")
            self.assertEqual(oct(os.stat(state.cookie_path).st_mode & 0o777), "0o600")

    def test_timeout_is_reported(self):
        with tempfile.TemporaryDirectory() as d:
            state = StateStore(d, "shop")
            with self.assertRaises(ValueError) as ctx:
                import_session(state, UrllibTransport(state.cookie_path), {"status": "timeout"}, storage_map={})
            self.assertIn("not completed", str(ctx.exception))

    def test_accepts_json_text(self):
        with tempfile.TemporaryDirectory() as d:
            state = StateStore(d, "shop")
            out = import_session(state, UrllibTransport(state.cookie_path),
                                 json.dumps({"status": "logged_in", "storage": {"t": "x"}, "cookies": []}), storage_map={"t": "token"})
            self.assertTrue(out["logged_in"])


if __name__ == "__main__":
    unittest.main()


class CartSurvivesLoginTest(unittest.TestCase):
    def test_guest_cart_lines_are_restored_into_the_account_cart(self):
        from grocer.items import ItemSpec
        from grocer.models import Cart, CartLine
        from grocer.stores.base import Store

        class Shop(Store):
            id, name = "shop", "Shop"
            browser_login = BrowserLogin(url="https://shop.example/", logged_in_js="1")
            session_storage = {"t": "token"}

            def __init__(self, state):
                self.state, self.http = state, type("H", (), {"transport": UrllibTransport(state.cookie_path)})()
                self.lines = [CartLine(id="A", name="A", qty=2, replace=True), CartLine(id="G", name="gift", qty=1, note="gift")]
                self.set_calls = []

            def cart(self):
                return Cart(store="shop", lines=self.lines)

            def after_login(self):
                self.lines = []                     # the account cart starts empty

            def cart_set(self, items):
                self.set_calls.append(items)
                return Cart(store="shop")

            def auth_status(self):
                return {"store": "shop", "logged_in": True}

        with tempfile.TemporaryDirectory() as d:
            shop = Shop(StateStore(d, "shop"))
            out = shop.auth_import({"status": "logged_in", "storage": {"t": "x"}, "cookies": []})
            self.assertEqual(shop.set_calls, [[ItemSpec("A", 2, True)]], "gifts are not re-added")
            self.assertEqual(out["restored_cart_lines"], 1)


class VisibleLoginTest(unittest.TestCase):
    def test_login_runs_the_browser_and_imports_the_session(self):
        from grocer.models import Cart
        from grocer.stores.base import Store

        calls = []

        class Shop(Store):
            id, name = "shop", "Shop"
            browser_login = BrowserLogin(url="https://shop.example/", logged_in_js="1", storage_keys=["t"])
            session_storage = {"t": "token"}

            def cart(self):
                return Cart(store="shop")

            def auth_status(self):
                return {"store": "shop", "logged_in": bool(self.state.get("token"))}

        def runner(login, profile_dir):
            calls.append((login.url, profile_dir))
            return {"status": "logged_in", "storage": {"t": "abc"}, "cookies": []}

        with tempfile.TemporaryDirectory() as d:
            state = StateStore(d, "shop")
            shop = Shop(http=type("H", (), {"transport": UrllibTransport(state.cookie_path)})(), state=state, config=None)
            shop.browser_runner = runner
            out = shop.login()
            self.assertTrue(out["logged_in"])
            self.assertEqual(state.get("token"), "abc")
            self.assertEqual(calls[0][0], "https://shop.example/")
            self.assertTrue(calls[0][1].endswith("browser-profile"))
            self.assertIn("page.goto", shop.login(print_code=True).playwright)


class CartReplaceKeepsGiftsTest(unittest.TestCase):
    def test_promo_gifts_are_not_removed(self):
        from grocer.items import ItemSpec
        from grocer.models import Cart, CartLine
        from grocer.stores.base import Store

        class Shop(Store):
            id, name = "shop", "Shop"

            def __init__(self):
                self.calls = []

            def cart(self):
                return Cart(store="shop", lines=[CartLine(id="G", name="gift", qty=1, note="gift"),
                                                 CartLine(id="OLD", name="old", qty=1)])

            def cart_set(self, items):
                self.calls.append(items)
                return Cart(store="shop")

        shop = Shop()
        shop.cart_replace([ItemSpec("A", 2)])
        self.assertEqual(shop.calls, [[ItemSpec("OLD", 0), ItemSpec("A", 2)]], "the shop's free gift line stays")

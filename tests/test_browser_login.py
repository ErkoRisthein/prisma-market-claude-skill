import unittest

from grocer import browser_login
from grocer.auth import BrowserLogin


class FakePage:
    def __init__(self, url="about:blank", logged_in_after=2, storage=None):
        self.url = url
        self.visits = []
        self.checks = 0
        self.logged_in_after = logged_in_after
        self.storage = storage or {}

    def goto(self, url, **kw):
        self.visits.append(url)
        self.url = url

    def evaluate(self, script, arg=None):
        if arg is not None:                      # storage read
            return {k: self.storage.get(k) for k in arg}
        self.checks += 1
        return self.checks >= self.logged_in_after

    def wait_for_timeout(self, ms):
        pass


class FakeContext:
    def __init__(self, page, cookies):
        self.pages = [page]
        self._cookies = cookies
        self.cookie_urls = None
        self.closed = False

    def cookies(self, urls):
        self.cookie_urls = urls
        return self._cookies

    def close(self):
        self.closed = True


class FakePlaywright:
    def __init__(self, context):
        self.context = context
        self.launch_kwargs = None
        self.chromium = self

    def launch_persistent_context(self, user_data_dir, **kw):
        self.launch_kwargs = {"user_data_dir": user_data_dir, **kw}
        return self.context

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def login(**kw):
    defaults = dict(url="https://www.shop.example/login", logged_in_js="window.ok", storage_keys=["t"],
                    cookie_urls=["https://www.shop.example"], stay_on_hosts=["shop.example"])
    return BrowserLogin(**{**defaults, **kw})


class BrowserLoginTest(unittest.TestCase):
    def test_opens_a_visible_chrome_with_its_own_profile_and_waits_for_the_login(self):
        page = FakePage(storage={"t": '"tok"'})
        ctx = FakeContext(page, [{"name": "SESSION", "value": "s"}])
        pw = FakePlaywright(ctx)
        result = browser_login.run(login(), "/tmp/profile", timeout_s=30, playwright_factory=lambda: pw, poll_s=0)
        self.assertEqual(pw.launch_kwargs, {"user_data_dir": "/tmp/profile", "channel": "chrome", "headless": False,
                                            "viewport": None})
        self.assertEqual(page.visits, ["https://www.shop.example/login"])
        self.assertEqual(result, {"status": "logged_in", "storage": {"t": '"tok"'}, "cookies": [{"name": "SESSION", "value": "s"}]})
        self.assertEqual(ctx.cookie_urls, ["https://www.shop.example"])
        self.assertTrue(ctx.closed)

    def test_shows_a_confirmation_before_closing(self):
        page = FakePage(storage={"t": "x"})
        page.scripts = []
        original = page.evaluate
        page.evaluate = lambda script, arg=None: (page.scripts.append(script), original(script, arg))[1]
        browser_login.run(login(), "/p", timeout_s=30, playwright_factory=lambda: FakePlaywright(FakeContext(page, [])), poll_s=0)
        self.assertTrue(any("Logged in" in s for s in page.scripts))

    def test_already_logged_in_profile_returns_at_once(self):
        page = FakePage(url="https://www.shop.example/", logged_in_after=1)
        result = browser_login.run(login(), "/p", timeout_s=30, playwright_factory=lambda: FakePlaywright(FakeContext(page, [])), poll_s=0)
        self.assertEqual(result["status"], "logged_in")
        self.assertEqual(page.visits, ["https://www.shop.example/login"])

    def test_timeout(self):
        page = FakePage(logged_in_after=10 ** 9)
        result = browser_login.run(login(), "/p", timeout_s=0, playwright_factory=lambda: FakePlaywright(FakeContext(page, [])), poll_s=0)
        self.assertEqual(result["status"], "timeout")

    def test_no_cookie_urls_reads_no_cookies(self):
        page = FakePage()
        ctx = FakeContext(page, [{"name": "OTHER_SITE", "value": "x"}])
        result = browser_login.run(login(cookie_urls=[]), "/p", timeout_s=30, playwright_factory=lambda: FakePlaywright(ctx), poll_s=0)
        self.assertEqual(result["cookies"], [])
        self.assertIsNone(ctx.cookie_urls)

    def test_check_script_awaits_promises(self):
        self.assertIn("await (window.ok)", browser_login.check_script("window.ok"))


if __name__ == "__main__":
    unittest.main()

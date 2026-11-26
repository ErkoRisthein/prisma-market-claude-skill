import gzip
import json
import unittest

from grocer.http import Http, Response, HttpError, BlockedError, decode_body
from tests.fakes import FakeTransport, respond


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.sleeps = []
        self.t = FakeTransport()
        self.http = Http(transport=self.t, headers={"User-Agent": "UA"}, retries=2, backoff=0.1, sleep=self.sleeps.append)

    def test_get_json_merges_default_headers_and_encodes_params(self):
        self.t.on("GET", r"/x", {"ok": 1})
        self.assertEqual(self.http.get_json("https://h/x", params={"q": "kodu juust", "n": 2}), {"ok": 1})
        sent = self.t.sent[0]
        self.assertEqual(sent.query, {"q": "kodu juust", "n": "2"})
        self.assertEqual(sent.headers["User-Agent"], "UA")
        self.assertIn("gzip", sent.headers["Accept-Encoding"])

    def test_commas_can_be_kept_literal(self):
        self.t.on("GET", r"/stock", {"ok": 1})
        self.http.get_json("https://h/stock", params={"skus": "A,B"}, safe=",")
        self.assertTrue(self.t.sent[0].url.endswith("skus=A,B"))

    def test_post_json_serialises_body(self):
        self.t.on("POST", r"/c", {"ok": 1})
        self.http.post_json("https://h/c", json={"a": "õ"})
        sent = self.t.sent[0]
        self.assertEqual(sent.headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(sent.body), {"a": "õ"})

    def test_retries_on_429_then_succeeds(self):
        self.t.on("GET", r"/r", respond({}, status=429), respond({"ok": 1}))
        self.assertEqual(self.http.get_json("https://h/r"), {"ok": 1})
        self.assertEqual(len(self.t.sent), 2)
        self.assertEqual(len(self.sleeps), 1)

    def test_gives_up_after_retries_with_status_in_message(self):
        self.t.on("GET", r"/r", respond({}, status=503))
        with self.assertRaises(HttpError) as ctx:
            self.http.get_json("https://h/r")
        self.assertIn("503", str(ctx.exception))
        self.assertEqual(len(self.t.sent), 3)

    def test_writes_are_never_retried_by_default(self):
        # A retried POST could place an order twice.
        self.t.on("POST", r"/submit", respond({}, status=502))
        with self.assertRaises(HttpError):
            self.http.post_json("https://h/submit", json={})
        self.assertEqual(len(self.t.sent), 1)

    def test_read_only_posts_can_opt_in_to_retries(self):
        self.t.on("POST", r"/search", respond({}, status=503), respond({"ok": 1}))
        self.assertEqual(self.http.post_json("https://h/search", json={}, retries=2), {"ok": 1})

    def test_client_error_is_not_retried(self):
        self.t.on("GET", r"/r", respond({"result": "nope"}, status=404))
        with self.assertRaises(HttpError) as ctx:
            self.http.get_json("https://h/r")
        self.assertEqual(ctx.exception.status, 404)
        self.assertEqual(len(self.t.sent), 1)

    def test_allow_error_returns_body(self):
        self.t.on("GET", r"/r", respond({"code": 500, "result": "bad"}, status=500))
        self.assertEqual(self.http.get_json("https://h/r", allow_error=True, retries=0), {"code": 500, "result": "bad"})

    def test_bot_challenge_page_is_reported(self):
        self.t.on("GET", r"/p", respond("<html><title>Just a moment...</title>", status=200))
        with self.assertRaises(BlockedError):
            self.http.get_text("https://h/p")

    def test_non_json_is_explained(self):
        self.t.on("GET", r"/j", respond("<html>oops</html>"))
        with self.assertRaises(HttpError) as ctx:
            self.http.get_json("https://h/j")
        self.assertIn("not JSON", str(ctx.exception))

    def test_gzip_bodies_are_decoded(self):
        raw = gzip.compress(b'{"a":1}')
        self.assertEqual(decode_body(raw, {"Content-Encoding": "gzip"}), b'{"a":1}')


if __name__ == "__main__":
    unittest.main()

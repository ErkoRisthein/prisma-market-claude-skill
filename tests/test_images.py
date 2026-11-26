import os
import tempfile
import unittest

from grocer.http import Http
from grocer.images import download_images
from grocer.models import Product
from grocer.stores.base import Store
from tests.fakes import FakeTransport, respond


class PictureStore(Store):
    id = "pic"
    name = "Pic"

    def images(self, product_id):
        return {"A": ["https://cdn/x/a_m.png", "https://cdn/x/a_2.png"], "B": ["https://cdn/b.jpg?w=1"]}.get(product_id, [])


class DownloadImagesTest(unittest.TestCase):
    def test_saves_main_image_per_product_with_right_extension(self):
        t = (FakeTransport().on("GET", r"a_m\.png", respond(b"\x89PNG data", headers={"Content-Type": "image/png"}))
             .on("GET", r"b\.jpg", respond(b"\xff\xd8 jpeg", headers={"Content-Type": "image/jpeg"})))
        with tempfile.TemporaryDirectory() as d:
            store = PictureStore(http=Http(transport=t, sleep=lambda s: None), state=None, config=None)
            out = download_images(store, ["A", "B", "C"], directory=d)
            self.assertEqual([o.get("id") for o in out], ["A", "B", "C"])
            self.assertTrue(out[0]["path"].endswith("pic-A.png"))
            self.assertTrue(out[1]["path"].endswith("pic-B.jpg"))
            self.assertEqual(open(out[0]["path"], "rb").read(), b"\x89PNG data")
            self.assertIn("error", out[2])
            self.assertEqual(len(t.sent), 2, "only the main image is fetched")


if __name__ == "__main__":
    unittest.main()

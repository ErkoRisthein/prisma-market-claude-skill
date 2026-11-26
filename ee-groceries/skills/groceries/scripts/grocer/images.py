"""Download product pictures so Claude can look at them (packaging, pouch vs jar, size)."""
from __future__ import annotations

import os
import tempfile
from concurrent.futures import ThreadPoolExecutor

EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif"}


def default_directory() -> str:
    return os.path.join(tempfile.gettempdir(), "grocer-images")


def download_images(store, ids: list[str], directory: str | None = None) -> list[dict]:
    directory = directory or default_directory()
    os.makedirs(directory, exist_ok=True)

    def fetch(product_id):
        try:
            urls = store.images(product_id)
            if not urls:
                return {"id": product_id, "error": "no image"}
            resp = store.http.request("GET", urls[0])
            if not resp.ok:
                return {"id": product_id, "url": urls[0], "error": f"HTTP {resp.status}"}
            ctype = {k.lower(): v for k, v in resp.headers.items()}.get("content-type", "").split(";")[0].strip()
            ext = EXTENSIONS.get(ctype) or os.path.splitext(urls[0].split("?")[0])[1] or ".img"
            path = os.path.join(directory, f"{store.id}-{product_id}{ext}")
            with open(path, "wb") as f:
                f.write(resp.body)
            return {"id": product_id, "path": path, "url": urls[0]}
        except Exception as e:  # report per product, keep going
            return {"id": product_id, "error": str(e)}

    with ThreadPoolExecutor(max_workers=min(6, len(ids) or 1)) as pool:
        return list(pool.map(fetch, ids))

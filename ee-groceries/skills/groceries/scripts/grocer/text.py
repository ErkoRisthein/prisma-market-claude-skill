"""Text cleanup shared by the store adapters."""
from __future__ import annotations

import html
import re


def strip_tags(text: str | None) -> str | None:
    """Remove markup, decode entities (&#213; -> Õ) and collapse whitespace."""
    if not text:
        return None
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", text))).replace(" ,", ",").strip() or None

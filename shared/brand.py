"""
Product brand: name, logo, colour. One folder rebrands everything (UI, page title, login
page, API title, build output name).

  branding/brand.example/   public default, committed
  branding/brand.local/     your own brand, git-ignored; wins when it has a brand.json

In the containers the folder is mounted at /app/branding.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

_ROOTS = (Path(__file__).resolve().parent.parent / "branding", Path("/app/branding"))
_DEFAULTS = {
    "name": "PolyVigil",
    "name_ar": "",
    "short_name": "PolyVigil",
    "slug": "polyvigil",
    "tagline": "",
    "tagline_ar": "",
    "logo": "logo.svg",
    "logo_light": "",    # symbol for the light theme; empty = the logo
    "lockup": "",        # full bilingual lockup (symbol + both names) for the sign-in page; dark theme
    "lockup_light": "",  # the same for the light theme
    "wordmark": "",      # compact horizontal lockup for the sidebar header; empty = symbol + names as text
    "wordmark_light": "",
    "loader": "",        # animated SVG shown while pages load; empty = plain text
    "loader_light": "",
    "favicon": "",   # browser-tab icon; empty = the logo
    "theme": "",     # optional CSS file overriding the colour tokens; empty = built-in look
    "theme_color": "#0a0f1c",
}


def brand_dir() -> Path | None:
    for root in _ROOTS:
        for name in ("brand.local", "brand.example"):
            if (root / name / "brand.json").is_file():
                return root / name
    return None


@lru_cache(maxsize=1)
def brand() -> dict:
    folder = brand_dir()
    data = dict(_DEFAULTS)
    if folder:
        data.update(json.loads((folder / "brand.json").read_text(encoding="utf-8")))
    data["name_ar"] = data.get("name_ar") or data["name"]
    return data


def title() -> str:
    """'Name - الاسم' for browser tabs, like the sign-in page shows it."""
    b = brand()
    return f"{b['name']} - {b['name_ar']}" if b["name_ar"] != b["name"] else b["name"]


def file_path(key: str) -> Path | None:
    """The brand folder's file named by brand.json[key] (logo, favicon, theme), if it exists."""
    folder = brand_dir()
    name = brand().get(key) or ""
    if not folder or not name:
        return None
    path = (folder / name).resolve()
    # Names come from brand.json; keep them inside the brand folder anyway.
    return path if path.is_file() and folder.resolve() in path.parents else None


def logo_path() -> Path | None:
    return file_path("logo")


if __name__ == "__main__":
    print(json.dumps(brand(), indent=2), logo_path())

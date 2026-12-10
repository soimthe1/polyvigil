from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from shared.brand import brand, file_path, title

router = APIRouter(prefix="/api/brand", tags=["brand"])
_CACHE = {"Cache-Control": "public, max-age=300"}


@router.get("")
def get_brand():
    """Public (the sign-in page needs it). Names, taglines and which brand files exist."""
    b = brand()
    return {k: b[k] for k in ("name", "name_ar", "short_name", "tagline", "tagline_ar", "theme_color")} | {
        "title": title(),
        "custom_logo": file_path("logo") is not None,
        "logo_light": file_path("logo_light") is not None,
        "lockup": file_path("lockup") is not None,
        "lockup_light": file_path("lockup_light") is not None,
        "wordmark": file_path("wordmark") is not None,
        "loader": file_path("loader") is not None,
        "theme": file_path("theme") is not None,
    }


@router.get("/{what}")
def get_file(what: str):
    """The brand's logo (and light-theme logo), lockups, favicon (falls back to the logo) or theme CSS."""
    if what not in ("logo", "logo_light", "lockup", "lockup_light", "wordmark", "wordmark_light", "loader", "loader_light", "favicon", "theme"):
        raise HTTPException(404, "Not found")
    fallback = {"favicon": "logo", "logo_light": "logo", "lockup_light": "lockup", "wordmark_light": "wordmark", "loader_light": "loader"}.get(what)
    path = file_path(what) or (file_path(fallback) if fallback else None)
    if not path:
        raise HTTPException(404, f"The brand folder has no {what}")
    return FileResponse(path, headers=_CACHE)

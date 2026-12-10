"""Settings edited in the console. Today: the AI profile (shared/runtime_settings.py)."""
from typing import Literal, Optional

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from shared import ai_providers, runtime_settings
from shared.config import load_config

router = APIRouter(prefix="/api/settings", tags=["settings"])


class AiSettings(BaseModel):
    enabled: bool
    provider: Literal["ollama", "openai"] = "ollama"
    base_url: str = ""
    model: str = ""
    suppress_thinking: bool = True
    timeout_seconds: int = 120
    api_key: Optional[str] = None  # None: keep the saved key; "": clear it


@router.get("/ai")
def get_ai():
    load_config().llm.enabled  # noqa: B018 - applies any stored override first
    current = ai_providers.profile("default")
    stored = runtime_settings.stored_ai()
    return {
        "source": "console" if stored else "config",
        "enabled": current["enabled"],
        "provider": current["provider"],
        "base_url": current["base_url"],
        "model": current["model"],
        "suppress_thinking": current["suppress_thinking"],
        "timeout_seconds": int(current["timeout"]),
        "api_key_set": bool(current["api_key"]),
    }


@router.put("/ai")
def put_ai(body: AiSettings, request: Request):
    values = body.model_dump()
    if body.enabled and (not body.base_url or not body.model):
        raise HTTPException(422, "Server address and model are required when AI is on")
    try:
        runtime_settings.merged_ai(values)  # validate before saving
    except ai_providers.AIError as exc:
        raise HTTPException(422, str(exc)) from exc
    runtime_settings.save_ai(values, getattr(request.state, "user", None))
    return get_ai()


@router.delete("/ai")
def reset_ai():
    runtime_settings.reset_ai()
    return get_ai()


@router.post("/ai/test")
def test_ai(body: AiSettings):
    return runtime_settings.test_ai(body.model_dump())

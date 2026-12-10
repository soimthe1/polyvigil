"""Config loader: merge order, local overlay, strict keys, *_FILE secrets."""
import copy

import pytest

from shared import ai_providers, config as config_mod
from shared.config import ConfigError, read_yaml, resolve_secret, validate


def expect_error(raw: dict, needle: str) -> None:
    with pytest.raises((ConfigError, ValueError)) as exc:
        validate(raw)
    assert needle in str(exc.value)


def test_public_config_is_valid_and_neutral(monkeypatch, tmp_path):
    # Read the committed files only: point the loader at a copy without config/local.
    folder = tmp_path / "config"
    folder.mkdir()
    for name in ("config.yaml", "config.prod.yaml"):
        (folder / name).write_text((config_mod._REPO_ROOT / "config" / name).read_text(encoding="utf-8"), encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_DIR_CANDIDATES", (folder,))
    dev = validate(read_yaml("dev"))
    assert dev.storage.postgres.host == "localhost"
    assert not dev.auth.enabled
    assert not ai_providers.enabled("media"), "media profile must ship disabled"
    prod = validate(read_yaml("prod"))
    assert prod.storage.postgres.host == "host.docker.internal", "config.prod.yaml not merged"
    assert prod.sql_server.username == dev.sql_server.username, "unchanged keys come from config.yaml"


def test_local_overlay_wins_and_prod_order(monkeypatch, tmp_path):
    folder = tmp_path / "config"
    (folder / "local").mkdir(parents=True)
    base = (config_mod._REPO_ROOT / "config" / "config.yaml").read_text(encoding="utf-8")
    (folder / "config.yaml").write_text(base, encoding="utf-8")
    (folder / "config.prod.yaml").write_text("storage:\n  postgres:\n    host: prodhost\n", encoding="utf-8")
    (folder / "local" / "config.yaml").write_text("sql_server:\n  name: ours\n", encoding="utf-8")
    (folder / "local" / "config.prod.yaml").write_text("storage:\n  postgres:\n    host: ourprod\n", encoding="utf-8")
    monkeypatch.setattr(config_mod, "CONFIG_DIR_CANDIDATES", (folder,))
    assert read_yaml("dev")["sql_server"]["name"] == "ours"
    assert read_yaml("dev")["storage"]["postgres"]["host"] == "localhost"
    assert read_yaml("prod")["storage"]["postgres"]["host"] == "ourprod"


def test_quickstart_config_is_valid(monkeypatch):
    monkeypatch.setattr(config_mod, "CONFIG_DIR_CANDIDATES", (config_mod._REPO_ROOT / "config" / "quickstart",))
    cfg = validate(read_yaml("quickstart"))
    assert cfg.sql_server.host == "mssql"


def test_rejects_secrets_and_unknown_keys():
    raw = read_yaml("dev")
    bad = copy.deepcopy(raw)
    bad["storage"]["postgres"]["password"] = "x"
    expect_error(bad, "password")
    bad = copy.deepcopy(raw)
    bad["sql_server"]["colour"] = "blue"
    expect_error(bad, "colour")
    bad = copy.deepcopy(raw)
    bad["typo_section"] = {}
    expect_error(bad, "typo_section")


def test_secret_from_file(monkeypatch, tmp_path):
    secret = tmp_path / "s"
    secret.write_text("hunter2\n", encoding="utf-8")
    monkeypatch.delenv("POLYVIGIL_TEST_SECRET", raising=False)
    monkeypatch.setenv("POLYVIGIL_TEST_SECRET_FILE", str(secret))
    assert resolve_secret("POLYVIGIL_TEST_SECRET") == "hunter2"
    monkeypatch.delenv("POLYVIGIL_TEST_SECRET_FILE")
    with pytest.raises(RuntimeError):
        resolve_secret("POLYVIGIL_TEST_SECRET")

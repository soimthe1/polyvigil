"""The release check catches the leaks it promises to catch."""
import importlib.util
import re
import struct
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("release_check", ROOT / "scripts" / "release_check.py")
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)


def check(tmp_path, monkeypatch, name, content, words=()):
    monkeypatch.setattr(rc, "ROOT", tmp_path)
    (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
    data = content if isinstance(content, bytes) else content.encode("utf-8")
    (tmp_path / name).write_bytes(data)
    return rc.scan([name], [re.compile(w.encode(), re.I) for w in words])


def png(*chunks):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))

    return rc.PNG_SIGNATURE + b"".join(chunk(k, b) for k, b in chunks) + chunk(b"IEND", b"")


def test_private_paths(tmp_path, monkeypatch):
    for path in ("config/local/config.yaml", "branding/brand.local/brand.json", "docs/local/x.md", ".env", ".env.prod"):
        assert check(tmp_path, monkeypatch, path, "x"), path
    assert not check(tmp_path, monkeypatch, ".env.example", "A=change_me")
    assert not check(tmp_path, monkeypatch, ".env.prod.example", "A=change_me")


def test_generic_leaks(tmp_path, monkeypatch):
    # Built at run time so this test file does not trip the check itself.
    assert check(tmp_path, monkeypatch, "a.md", "host " + ".".join(["10", "1", "2", "3"]))
    assert check(tmp_path, monkeypatch, "a.md", "mail bob" + "@corp.internal")
    assert not check(tmp_path, monkeypatch, "a.md", "bob@example.com 127.0.0.1 192.0.2.10 0.0.0.0 1.2.3.999")


def test_png_metadata_checked_pixels_skipped(tmp_path, monkeypatch):
    assert not check(tmp_path, monkeypatch, "a.png", png((b"IDAT", b" AcmeCorp ")), words=["acmecorp"])
    assert check(tmp_path, monkeypatch, "a.png", png((b"tEXt", b"Author" + rc.NUL + b"AcmeCorp")), words=["acmecorp"])


def test_forbidden_words(tmp_path, monkeypatch):
    assert check(tmp_path, monkeypatch, "a.py", "# owned by AcmeCorp", words=["acmecorp"])
    assert not check(tmp_path, monkeypatch, "a.py", "# neutral", words=["acmecorp"])


def test_secrets_by_shape(tmp_path, monkeypatch):
    # Fake secrets assembled at run time, so this file itself carries none.
    samples = {
        "private key": "-----BEGIN " + "RSA PRIVATE KEY-----",
        "GitHub token": "token=" + "ghp" + "_" + "a1B2" * 9,
        "AWS access key": "AKIA" + "ABCDEFGHIJKLMNOP",
        "Slack token": "xox" + "b-" + "1234567890-abcdef",
        "Google API key": "AIza" + "S" * 35,
        "API secret key": "sk-" + "x9" * 20,
        "JSON web token": "eyJ" + "a" * 12 + ".eyJ" + "b" * 12 + "." + "c" * 12,
        "connection string": "postgresql://app:" + "Hunter2x" + "@db.internal:5432/x",
    }
    for name, text in samples.items():
        assert check(tmp_path, monkeypatch, "a.md", text), name


def test_connection_string_placeholders_are_fine(tmp_path, monkeypatch):
    for text in ("postgresql://user:<password>@host/db", "redis://:${REDIS_PASSWORD}@redis:6379",
                 "postgresql+psycopg2://user:change_me@localhost/x", "mongodb://monitor:****@mongo:27017",
                 "https://github.com/owner/repo"):
        assert not check(tmp_path, monkeypatch, "a.md", text), text

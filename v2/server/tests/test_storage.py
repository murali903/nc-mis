"""File storage: the local back end and the Supabase Storage back end (with the network faked)."""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from app import db, storage


@pytest.fixture()
def local(monkeypatch):
    tmp = tempfile.TemporaryDirectory()
    monkeypatch.setattr(db, "UPLOAD_DIR", Path(tmp.name) / "up")
    monkeypatch.delenv("MIS_SUPABASE_URL", raising=False)
    monkeypatch.delenv("MIS_SUPABASE_SERVICE_KEY", raising=False)
    yield
    tmp.cleanup()


def test_local_round_trip(local):
    assert storage.backend() == "local"
    storage.put("a.txt", b"hello", "text/plain")
    assert storage.get("a.txt") == b"hello"
    storage.delete("a.txt")
    assert storage.get("a.txt") is None
    storage.delete("a.txt")  # deleting twice is harmless


def test_supabase_round_trip(monkeypatch):
    monkeypatch.setenv("MIS_SUPABASE_URL", "https://example.supabase.co/")
    monkeypatch.setenv("MIS_SUPABASE_SERVICE_KEY", "service-key")
    store, calls = {}, []

    def fake(method, path, body=None, ctype=None, extra=None):
        calls.append((method, path))
        if path.startswith("bucket"):
            return (200, b"{}") if method == "GET" else (200, b"{}")
        name = path.split("/", 2)[2]
        if method == "POST":
            store[name] = body
            return 200, b"{}"
        if method == "GET":
            return (200, store[name]) if name in store else (400, b"not found")
        if method == "DELETE":
            store.pop(name, None)
            return 200, b"{}"

    monkeypatch.setattr(storage, "_call", fake)
    assert storage.backend() == "supabase"
    storage.ensure_bucket()
    storage.put("doc one.pdf", b"%PDF-1", "application/pdf")
    assert storage.get("doc one.pdf") == b"%PDF-1"
    assert storage.get("missing.pdf") is None
    storage.delete("doc one.pdf")
    assert storage.get("doc one.pdf") is None
    # names are url-quoted on the wire
    assert any("doc%20one.pdf" in p for _, p in calls)


def test_supabase_failure_is_reported(monkeypatch):
    monkeypatch.setenv("MIS_SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("MIS_SUPABASE_SERVICE_KEY", "k")
    monkeypatch.setattr(storage, "_call", lambda *a, **k: (500, b"boom"))
    with pytest.raises(storage.StorageError):
        storage.put("x.txt", b"x")


def test_new_secret_key_goes_in_apikey_only(monkeypatch):
    monkeypatch.setenv("MIS_SUPABASE_URL", "https://example.supabase.co")
    monkeypatch.setenv("MIS_SUPABASE_SERVICE_KEY", "sb_secret_abc")
    seen = {}

    class R:
        status = 200
        def read(self): return b"{}"
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def fake_open(req, timeout=0):
        seen.update({k.lower(): v for k, v in req.header_items()})
        return R()

    monkeypatch.setattr(storage.urllib.request, "urlopen", fake_open)
    storage.put("a.txt", b"x")
    assert seen["apikey"] == "sb_secret_abc" and "authorization" not in seen

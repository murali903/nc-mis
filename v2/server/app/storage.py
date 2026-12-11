"""File storage for uploaded documents.

Two back ends behind one small interface:

  * Supabase Storage (a private bucket) when MIS_SUPABASE_URL and
    MIS_SUPABASE_SERVICE_KEY are set. Use this in production: the host's disk is
    usually wiped on every deploy, the bucket is not.
  * The local uploads folder otherwise (development and tests).

The service key never leaves the server. Files are always served through the
API, which checks the caller's access to the record first.
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request

from . import db

BUCKET = os.environ.get("MIS_STORAGE_BUCKET", "mis-files")
if db.PREVIEW and BUCKET == "mis-files":
    BUCKET = "mis-files-dev"
TIMEOUT = 30


class StorageError(Exception):
    pass


def _cfg() -> tuple[str, str] | None:
    url = (os.environ.get("MIS_SUPABASE_URL") or "").rstrip("/")
    key = os.environ.get("MIS_SUPABASE_SERVICE_KEY") or ""
    return (url, key) if url and key else None


def backend() -> str:
    return "supabase" if _cfg() else "local"


def _call(method: str, path: str, body: bytes | None = None, ctype: str | None = None, extra: dict | None = None):
    url, key = _cfg()
    # The older service_role key is a JWT and is sent both ways. The newer secret key (sb_secret_...)
    # is not a JWT: it goes in the apikey header only.
    headers = {"apikey": key}
    if key.startswith("eyJ"):
        headers["Authorization"] = "Bearer " + key
    if ctype:
        headers["Content-Type"] = ctype
    headers.update(extra or {})
    req = urllib.request.Request(url + "/storage/v1/" + path, data=body, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise StorageError("The file store could not be reached") from e


def _object(name: str) -> str:
    return "object/%s/%s" % (BUCKET, urllib.parse.quote(name))


def ensure_bucket() -> None:
    """Create the private bucket if it does not exist yet (safe to call repeatedly)."""
    if not _cfg():
        return
    code, _ = _call("GET", "bucket/" + BUCKET)
    if code == 200:
        return
    code, data = _call("POST", "bucket", json.dumps({"id": BUCKET, "name": BUCKET, "public": False}).encode(), "application/json")
    if code not in (200, 201, 409):
        raise StorageError("Could not create the file bucket (%s): %s" % (code, data[:200]))


def put(name: str, blob: bytes, mime: str | None = None) -> None:
    if _cfg():
        code, data = _call("POST", _object(name), blob, mime or "application/octet-stream", {"x-upsert": "true"})
        if code not in (200, 201):
            raise StorageError("The file could not be saved (%s)" % code)
        return
    db.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    (db.UPLOAD_DIR / name).write_bytes(blob)


def get(name: str) -> bytes | None:
    if _cfg():
        code, data = _call("GET", _object(name))
        return data if code == 200 else None
    path = db.UPLOAD_DIR / name
    return path.read_bytes() if path.exists() else None


def delete(name: str) -> None:
    if _cfg():
        try:
            _call("DELETE", _object(name))
        except StorageError:
            pass
        return
    try:
        (db.UPLOAD_DIR / name).unlink()
    except OSError:
        pass

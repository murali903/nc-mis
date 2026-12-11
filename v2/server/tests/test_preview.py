"""A preview (dev branch) deployment must not use the live schema or file bucket."""
import os
import subprocess
import sys
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1]


def _names(**env):
    base = {k: v for k, v in os.environ.items() if k not in ("VERCEL_ENV", "MIS_PG_SCHEMA", "MIS_STORAGE_BUCKET")}
    base.update(env, MIS_DATABASE_URL="")
    out = subprocess.run([sys.executable, "-c", "from app import db, storage; print(db.PG_SCHEMA, storage.BUCKET)"],
                         cwd=SERVER, env=base, capture_output=True, text=True, check=True)
    return out.stdout.split()


def test_live_site_uses_the_live_names():
    assert _names(VERCEL_ENV="production") == ["mis", "mis-files"]


def test_preview_never_uses_the_live_names():
    assert _names(VERCEL_ENV="preview") == ["mis_dev", "mis-files-dev"]
    assert _names(VERCEL_ENV="preview", MIS_PG_SCHEMA="mis", MIS_STORAGE_BUCKET="mis-files") == ["mis_dev", "mis-files-dev"]

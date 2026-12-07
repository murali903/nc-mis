"""Vercel entry point: serves the Navya Procure API and screens from one function."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "v2" / "server"))

from app.main import app  # noqa: E402,F401

"""Pytest bootstrap: make the ``src`` package importable regardless of the
directory pytest is invoked from.  Runtime entry points (uvicorn/worker) do
not use this file.
"""
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

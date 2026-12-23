"""Root conftest: make the repository root importable from tests.

`python -m pytest` already prepends the CWD, but a bare `pytest` invocation
does not. This hook guarantees that ticket-module imports (config, boa,
repo_map, server_ctl, harness, ...) work under every invocation style.
Pre-existing bootstrap file - see ARCHITECTURE.md §0; do not recreate.
"""
import sys
from pathlib import Path

ROOT = str(Path(__file__).resolve().parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
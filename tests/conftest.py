"""Shared test fixtures."""
import sys
from pathlib import Path

# Make src/ importable when tests are run from the project root.
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

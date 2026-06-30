"""Allow running the CLI as ``python -m candidate_transformer``."""
from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())

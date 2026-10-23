from __future__ import annotations

import argparse
import json
from pathlib import Path

from .demo import run_demo


def main() -> None:
    parser = argparse.ArgumentParser(description="Long-horizon search-domain demo")
    parser.add_argument("--demo", action="store_true", help="run the deterministic demo")
    parser.add_argument("--checkpoint", type=Path, default=None)
    args = parser.parse_args()
    if not args.demo:
        parser.error("use --demo")
    print(json.dumps(run_demo(args.checkpoint).to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

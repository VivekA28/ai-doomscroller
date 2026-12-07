"""Smoke-test Brave Reel discovery with an optional topic argument."""

import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

from src.instagram_discovery import InstagramDiscovery
from src.platform_adapter import PlatformAdapterError


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("topic", nargs="?", default="JDM cars")
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().with_name(".env"))
    try:
        candidates = InstagramDiscovery().search(args.topic)
    except PlatformAdapterError as error:
        print(error, file=sys.stderr)
        return 1

    print(f"Found {len(candidates)} Reel candidates.")
    for candidate in candidates:
        print(candidate.metadata["canonical_url"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

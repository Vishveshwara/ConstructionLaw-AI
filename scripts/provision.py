import argparse
from datetime import date
import json

from src.config import Settings
from src.retrieval.provisions import lookup_provision, read_provisions
from src.runtime import open_index


def main():
    parser = argparse.ArgumentParser(description="Look up a tracked provision as of a date")
    parser.add_argument("--id", required=True, choices=sorted(read_provisions()))
    parser.add_argument("--as-of", required=True, type=date.fromisoformat)
    args = parser.parse_args()
    history = read_provisions()[args.id]
    index = open_index(Settings())
    try:
        report = lookup_provision(history, args.as_of, index.active())
        print(json.dumps(report, indent=2))
    finally:
        index.client.close()


if __name__ == "__main__":
    main()

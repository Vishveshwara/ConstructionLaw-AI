import argparse
import json
from pathlib import Path

from src.evaluation.answers import score_reviewed_answers


def main():
    parser = argparse.ArgumentParser(description="Aggregate human-reviewed answer benchmark labels")
    parser.add_argument("reviewed", type=Path)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.reviewed.read_text(encoding="utf-8").splitlines() if line.strip()]
    print(json.dumps(score_reviewed_answers(rows), indent=2))


if __name__ == "__main__":
    main()

import argparse
import json

from src.config import Settings
from src.runtime import open_index, open_search
from src.schemas import Scope


def main():
    parser = argparse.ArgumentParser(description="Find source passages without a generation model")
    parser.add_argument("--query", required=True)
    parser.add_argument("--mode", choices=["source_lookup", "project_assessment"], default="source_lookup")
    parser.add_argument("--edition")
    parser.add_argument("--state")
    parser.add_argument("--as-of")
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--no-rerank", action="store_true")
    args = parser.parse_args()
    scope = Scope(mode=args.mode, edition=args.edition, state=args.state, as_of=args.as_of)
    settings = Settings()
    index = open_index(settings)
    try:
        search = open_search(index, settings, fixture=args.fixture, rerank=not args.no_rerank)
        trace = search.search(args.query, scope)
        report = {"mode": scope.mode, "snapshot": search.snapshot.id, "stage_ms": trace["ms"], "warnings": trace["warnings"],
                  "citations": [search.citation(identifier) for identifier in trace["result"]]}
        if not trace["eligible"]:
            report["notice"] = "No indexed source meets the requested edition, jurisdiction and date review requirements."
        elif scope.mode == "source_lookup":
            report["notice"] = "Passages refer to the indexed editions. Current applicability requires a reviewed assessment."
        print(json.dumps(report, indent=2))
    finally:
        index.client.close()


if __name__ == "__main__":
    main()

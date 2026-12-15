import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
import subprocess
from uuid import uuid4

from src.config import Settings
from src.evaluation.metrics import rank_metrics
from src.runtime import open_index, open_search
from src.schemas import Scope

EXPERIMENTS = {"E1": "sparse", "E2": "dense", "E3": "fused", "E4": "dense_reranked", "E5": "reranked"}


def main():
    parser = argparse.ArgumentParser(description="Run retrieval ablations against labelled source pages")
    parser.add_argument("--dataset", type=Path, default=Path("data/evaluation/dev.jsonl"))
    parser.add_argument("--out", type=Path)
    parser.add_argument("--no-rerank", action="store_true")
    args = parser.parse_args()
    settings = Settings()
    index = open_index(settings)
    try:
        search = open_search(index, settings, rerank=not args.no_rerank)
        dataset_bytes = args.dataset.read_bytes()
        rows = []
        groups = defaultdict(list)
        for line in dataset_bytes.decode("utf-8").splitlines():
            if not line.strip():
                continue
            label = json.loads(line)
            if not label["gold"]:
                raise ValueError(f"{label['id']} has no ranking labels; score dispositions separately")
            scope = Scope(edition=label["edition"])
            trace = search.search(label["query"], scope, use_exact=False, dense_ablation=True)
            if trace["warnings"] or not trace["eligible"]:
                raise RuntimeError(f"Benchmark unavailable for {label['id']}: {trace['warnings']}")
            for experiment, stage in EXPERIMENTS.items():
                if args.no_rerank and experiment in {"E4", "E5"}:
                    continue
                ranking = trace["rankings"][stage]
                units = []
                for identifier, _ in ranking:
                    passage = search.snapshot.passages[identifier]
                    pages = {span.pdf_page for span in passage.spans}
                    expected_page = label.get("pdf_page")
                    versioned_key = f"{passage.edition}/{passage.provision}"
                    if expected_page is not None and expected_page not in pages:
                        versioned_key += f"/p{min(pages)}"
                    units.append(versioned_key)
                scores = rank_metrics(units, label["gold"])
                groups[experiment].append(scores)
                rows.append({"id": label["id"], "experiment": experiment, "scores": scores,
                             "ranking": ranking, "top_units": list(dict.fromkeys(units))[:5],
                             "shared_stage_ms": trace["ms"], "truncated_pairs": trace["truncated_pairs"]})
        if not rows:
            raise ValueError("Dataset is empty")
        revision = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        result = {"snapshot": search.snapshot.id, "embedding_model": search.snapshot.model,
                  "reranker": search.reranker.identity if search.reranker else None,
                  "dataset": str(args.dataset), "dataset_sha256": sha256(dataset_bytes).hexdigest(),
                  "git_head": revision, "questions": len(next(iter(groups.values()))),
                  "metrics": {key: {metric: mean(score[metric] for score in scores)
                                    for metric in scores[0]} for key, scores in groups.items()},
                  "summary_note": "Precision, recall, and NDCG use K=5. MRR uses the full returned ranking."}
        out = args.out or Path("results") / uuid4().hex
        out.mkdir(parents=True, exist_ok=True)
        (out / "summary.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        (out / "rankings.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
        print(json.dumps(result | {"output": str(out)}, indent=2))
    finally:
        index.client.close()


if __name__ == "__main__":
    main()

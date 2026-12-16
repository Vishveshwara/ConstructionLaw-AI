import argparse
from hashlib import sha256
from http.client import HTTPConnection
import json
from pathlib import Path
from statistics import median

from src.agents.reasoning import create_reasoner
from src.agents.workflow import build_graph
from src.config import Settings
from src.evaluation.answers import run_case, summarize_recovery
from src.runtime import open_index, open_search


def model_digest(reasoner):
    connection = HTTPConnection(reasoner.host, reasoner.port, timeout=None)
    try:
        connection.request("GET", "/api/tags")
        response = connection.getresponse()
        if response.status == 200:
            for model in json.load(response)["models"]:
                if model["name"] == reasoner.model:
                    return model["digest"]
        raise ValueError("LLM_MODEL must match an installed Ollama tag from `ollama list`.")
    finally:
        connection.close()


def main():
    parser = argparse.ArgumentParser(description="Run A1–A4 and export answers for manual review")
    parser.add_argument("--configuration", choices=["A1", "A2", "A3", "A4"], default="A1")
    parser.add_argument("--dataset", type=Path, default=Path("data/evaluation/answers.jsonl"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--case", action="append", help="Run a specific case ID. Repeat to select more cases.")
    parser.add_argument("--inject-timeout", choices=["building", "legal", "safety"],
                        help="Inject a timeout before the named worker's first retrieval in each case that dispatches it.")
    args = parser.parse_args()
    if args.inject_timeout and args.configuration not in {"A3", "A4"}:
        parser.error("--inject-timeout requires A3 or A4.")
    content = args.dataset.read_bytes()
    cases = [json.loads(line) for line in content.splitlines() if line.strip()]
    ids = {case["id"] for case in cases}
    if not cases or len(ids) != len(cases) or set(args.case or []) - ids:
        parser.error("Use a nonempty dataset with unique IDs and select existing cases.")
    if args.case:
        cases = [case for case in cases if case["id"] in args.case]
    settings = Settings()
    if not settings.generation_configured:
        parser.error("Set LLM_PROVIDER, LLM_MODEL and any API key required by the provider.")
    reasoner = create_reasoner(settings)
    digest = model_digest(reasoner) if settings.llm_provider == "ollama" else None
    index = open_index(settings)
    try:
        search = open_search(index, settings)
        model_editions = frozenset(source.edition for source in search.snapshot.sources.values()
                                   if not source.demo_only and (source.allow_model or
                                                                source.edition in settings.configured_model_editions))
        if not model_editions:
            edition_setting = "OLLAMA_SOURCE_EDITIONS" if settings.llm_provider == "ollama" else "CLOUD_SOURCE_EDITIONS"
            parser.error(f"The snapshot has no editions enabled for model use. Check {edition_setting}.")
        graph = (build_graph(search, reasoner, model_source_editions=model_editions,
                             review_enabled=args.configuration in {"A3", "A4"},
                             retries_enabled=args.configuration == "A4",
                             benchmark_timeout_worker=args.inject_timeout)
                 if args.configuration != "A1" else None)
        args.out.mkdir(parents=True, exist_ok=False)
        rows = []
        with (args.out / "answers.jsonl").open("w", encoding="utf-8") as out:
            for case in cases:
                row = run_case(search, reasoner, case, model_editions, graph=graph)
                rows.append(row)
                out.write(json.dumps(row) + "\n")
                out.flush()
                print(case["id"], row["result"]["status"], flush=True)
        durations = [row["result"]["latency_ms"] for row in rows if row["result"]["model_calls"]]
        summary = {"configuration": args.configuration, "snapshot": search.snapshot.id, "embedding_model": search.snapshot.model,
                   "reranker": search.reranker.identity, "provider": settings.llm_provider,
                   "model": settings.llm_model, "model_digest": digest,
                   "dataset_sha256": sha256(content).hexdigest(), "case_ids": [case["id"] for case in cases],
                   "model_editions": sorted(model_editions), "model_calls": sum(row["result"]["model_calls"] for row in rows),
                   "median_model_path_ms": median(durations) if durations else None,
                   "gold_evidence_groups": sum(row["checks"]["gold_evidence_groups"] for row in rows),
                   "gold_evidence_groups_cited": sum(row["checks"]["gold_evidence_groups_cited"] for row in rows),
                   "expected_abstentions": sum(row["checks"]["expected_abstention"] for row in rows),
                   "expected_abstentions_observed": sum(row["checks"]["expected_abstention"] and row["checks"]["abstained"] for row in rows),
                   "errors": sum(row["result"]["status"] == "error" for row in rows),
                   "injected_timeout_worker": args.inject_timeout,
                   "manual_review_required": True}
        if args.configuration in {"A3", "A4"}:
            summary["recovery"] = summarize_recovery(rows)
        (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    finally:
        index.client.close()


if __name__ == "__main__":
    main()

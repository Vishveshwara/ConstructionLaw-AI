import argparse
import json
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver

from src.agents.reasoning import create_reasoner
from src.agents.workflow import build_graph, run_input
from src.config import Settings
from src.runtime import open_index, open_search
from src.schemas import Scope


def main():
    parser = argparse.ArgumentParser(description="Run planning, worker searches, judging and targeted recovery")
    parser.add_argument("--query", required=True)
    parser.add_argument("--edition")
    parser.add_argument("--state", default="IN-TN")
    parser.add_argument("--fixture", action="store_true")
    parser.add_argument("--fault", choices=["none", "timeout_once", "unsupported_once", "unsupported_persistent"],
                        default="none")
    args = parser.parse_args()
    settings = Settings()
    if args.fault != "none" and not (args.fixture and settings.allow_faults):
        parser.error("Fault scenarios require --fixture, APP_ENV=demo and FAULT_LAB_ENABLED=true")
    try:
        reasoner = create_reasoner(settings, fixture=args.fixture)
    except ValueError as error:
        parser.error(str(error))
    index = open_index(settings)
    try:
        search = open_search(index, settings, fixture=args.fixture)
        with SqliteSaver.from_conn_string(str(settings.data_dir / "runs.sqlite3")) as checkpointer:
            graph = build_graph(search, reasoner, fixture=args.fixture,
                                checkpointer=checkpointer, allow_faults=settings.allow_faults,
                                model_source_editions=settings.configured_model_editions)
            scope = Scope(edition=args.edition, state=args.state)
            thread = {"configurable": {"thread_id": uuid4().hex}, "recursion_limit": 24}
            for step in graph.stream(run_input(args.query, scope, args.fault), thread, stream_mode="updates"):
                for update in step.values():
                    for event in update.get("events", []):
                        print(json.dumps(event), flush=True)
            print(json.dumps(graph.get_state(thread).values["report"], indent=2))
    finally:
        index.client.close()


if __name__ == "__main__":
    main()

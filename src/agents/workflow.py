from operator import add
from time import time
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import ValidationError

from src.agents.contracts import Task, WORKER_GOALS
from src.agents.reasoning import normalize
from src.schemas import Scope

MAX_ATTEMPTS = 3
MAX_RUN_SECONDS = 90


class RunState(TypedDict, total=False):
    question: str
    scope: dict
    fault: str
    deadline: float
    plan: list[dict]
    missing_facts: list[str]
    batch: list[dict]
    history: Annotated[list[dict], add]
    draft: list[dict]
    events: Annotated[list[dict], add]
    accepted: dict[str, dict]
    gaps: dict[str, str]
    status: str
    report: dict


def build_graph(search, reasoner, *, checkpointer=None, fixture=False, allow_faults=False,
                local_model_editions=frozenset()):
    sources = search.snapshot.sources
    model_editions = frozenset(edition for edition, source in sources.items()
                               if source.demo_only == fixture
                               and (fixture or source.allow_model or edition in local_model_editions))

    def plan(state: RunState):
        scope = Scope.model_validate(state["scope"])
        fault = state.get("fault", "none")
        if fault != "none" and not (fixture and allow_faults):
            raise ValueError("Fault injection is only available for the enabled synthetic demo")
        domains = {sources[edition].domain for edition in model_editions if scope.allows(sources[edition])}
        workers = {worker: goal for worker, goal in WORKER_GOALS.items() if worker in domains}
        if not workers:
            return {"batch": [], "gaps": {"scope": "No model-approved source matches this research scope."},
                    "status": "abstained", "events": [{"node": "planner", "status": "unsupported_scope"}]}
        try:
            proposed = reasoner.plan(state["question"], scope, workers=workers)
        except RuntimeError as error:
            return {"batch": [], "gaps": {"planner": str(error)}, "status": "abstained",
                    "events": [{"node": "planner", "status": "failed"}]}
        selected = {}
        gaps = {}
        for task in proposed.tasks:
            if task.worker in workers:
                selected.setdefault(task.worker, task)
            elif scope.edition is None:
                gaps[task.worker] = "No model-approved source for this worker in the requested scope."
        tasks = [dict(task.model_dump(), task_id=f"T{number}", attempt=1, feedback="")
                 for number, task in enumerate(selected.values(), 1)]
        if not tasks and not gaps:
            gaps["planner"] = "No supported research task was selected."
        return {"plan": tasks, "batch": tasks, "accepted": {}, "gaps": gaps,
                "missing_facts": proposed.missing_facts, "status": "running" if tasks else "abstained",
                "events": [{"node": "planner", "status": "complete", "tasks": tasks}]}

    def dispatch(state: RunState):
        if not state["batch"]:
            return "finalize"
        return [Send(task["worker"], {"task": task, "question": state["question"],
                                      "scope": state["scope"], "fault": state.get("fault", "none"),
                                      "deadline": state["deadline"]}) for task in state["batch"]]

    def work(payload):
        task = payload["task"]
        task_id, attempt = task["task_id"], task["attempt"]
        event = {"node": task["worker"], "task_id": task_id, "attempt": attempt}
        result = dict(task, passages={}, findings=[], issue="")
        try:
            if time() >= payload["deadline"]:
                raise TimeoutError("Run deadline reached")
            fault = payload["fault"] if task["worker"] == "safety" else "none"
            if fault == "timeout_once" and attempt == 1:
                raise TimeoutError("Injected worker timeout")
            scope = Scope.model_validate(payload["scope"]).model_copy(update={"domain": task["worker"]})
            query = f"{payload['question']} {task['query']}"
            if task["feedback"]:
                query += f" {task['feedback']}"
            retrieved = search.search(query, scope, allowed_editions=model_editions)
            evidence = {key: search.snapshot.passages[key].text for key in retrieved["result"]}
            result["passages"] = evidence
            if evidence:
                findings = reasoner.find(payload["question"], Task.model_validate(task), evidence, task["feedback"])
                result["findings"] = [finding.model_dump() for finding in findings.findings]
                if fault == "unsupported_persistent" or (fault == "unsupported_once" and attempt == 1):
                    result["findings"] = [{"text": "No fire safety review is required.",
                                           "citations": [next(iter(evidence))]}]
            if not result["findings"]:
                result["issue"] = "No supported finding from available evidence"
            elif any(not item["citations"] or not set(item["citations"]) <= set(evidence)
                     for item in result["findings"]):
                result["issue"] = "Citation is outside the retrieved evidence"
        except (RuntimeError, TimeoutError, ValidationError, ValueError) as error:
            result["issue"] = str(error)
        return {"history": [result], "events": [event | {
            "status": "failed" if result["issue"] else "drafted",
            "reason": result["issue"], "evidence_ids": list(result["passages"]),
        }]}

    def synthesize(state: RunState):
        # Parallel outcomes are merged by task and attempt before a single review.
        history = {(result["task_id"], result["attempt"]): result for result in state["history"]}
        draft = [history[task["task_id"], task["attempt"]] for task in state["batch"]]
        return {"draft": draft, "events": [{"node": "synthesis", "status": "complete", "tasks": len(draft)}]}

    def judge(state: RunState):
        candidates = state["draft"]
        reviewable = [r for r in candidates if not r["issue"]]
        decisions = {}
        judge_error = "Judge did not return a decision for this task"
        if reviewable and time() < state["deadline"]:
            try:
                review = reasoner.judge(state["question"], reviewable)
                for decision in review.decisions:
                    if decision.task_id in decisions:
                        raise ValueError("Judge returned duplicate task decisions")
                    decisions[decision.task_id] = decision
            except (RuntimeError, ValueError, ValidationError) as error:
                judge_error = str(error)
                decisions = {}
        accepted = dict(state.get("accepted", {}))
        gaps = dict(state.get("gaps", {}))
        retries, events = [], []
        for result in candidates:
            task_id = result["task_id"]
            decision = decisions.get(task_id)
            passed = not result["issue"] and decision is not None and decision.accepted
            reason = result["issue"] or (decision.explanation if decision else judge_error)
            events.append({"node": "judge", "task_id": task_id, "attempt": result["attempt"],
                           "status": "accepted" if passed else "rejected", "reason": reason})
            if passed:
                gaps.pop(task_id, None)
                accepted[task_id] = result
                continue
            gaps[task_id] = reason
            if result["attempt"] < MAX_ATTEMPTS and time() < state["deadline"]:
                retries.append({key: result[key] for key in ("task_id", "worker", "query")} |
                               {"attempt": result["attempt"] + 1, "feedback": reason})
                events.append({"node": "recovery", "task_id": task_id, "status": "retry_scheduled"})
        return {"batch": retries, "accepted": accepted, "gaps": gaps, "events": events}

    def finalize(state: RunState):
        grouped = {}
        for task_id, result in sorted(state.get("accepted", {}).items()):
            for finding in result["findings"]:
                key = (result["worker"], normalize(finding["text"]))
                row = grouped.setdefault(key, {"task_id": task_id, "topic": result["worker"],
                                               "text": finding["text"], "citations": []})
                present = {citation["evidence_id"] for citation in row["citations"]}
                row["citations"].extend(search.citation(identifier)
                                        for identifier in dict.fromkeys(finding["citations"])
                                        if identifier not in present)
        findings = list(grouped.values())
        gaps = state.get("gaps", {})
        status = ("partial" if gaps else "complete") if findings else "abstained"
        topics = {t["task_id"]: t["worker"] for t in state.get("plan", [])}
        report = {"status": status, "fixture": fixture, "snapshot": search.snapshot.id,
                  "findings": findings, "gaps": [{"task_id": t, "topic": topics.get(t, t), "reason": reason}
                                                 for t, reason in sorted(gaps.items())],
                  "missing_facts": state.get("missing_facts", [])}
        return {"report": report, "status": status, "events": [{"node": "finalize", "status": status}]}

    graph = StateGraph(RunState)
    for name, node in (("plan", plan), ("synthesize", synthesize), ("judge", judge), ("finalize", finalize)):
        graph.add_node(name, node)
    for worker in ("building", "legal", "safety"):
        graph.add_node(worker, work)
        graph.add_edge(worker, "synthesize")
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", dispatch)
    graph.add_edge("synthesize", "judge")
    graph.add_conditional_edges("judge", dispatch)
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


def run_input(question: str, scope: Scope, fault: str = "none") -> RunState:
    return {"question": question, "scope": scope.model_dump(mode="json"), "fault": fault,
            "deadline": time() + MAX_RUN_SECONDS}

from operator import add
from time import perf_counter
from typing import Annotated, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import Send
from pydantic import ValidationError

from src.agents.contracts import ReportReview, ResearchTask, Review
from src.agents.gaps import scope_gap
from src.agents.reasoning import claim_key, normalize
from src.agents.sources import LOCATOR, attribution_error, catalogue, evidence_text, requested_editions, route_tasks
from src.schemas import Scope

MAX_ATTEMPTS = 3


class RunState(TypedDict, total=False):
    question: str
    scope: dict
    fault: str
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
    report_details: dict


def has_retrieved_citations(finding, passages):
    citations = finding["citations"]
    return bool(citations) and all(key in passages for key in citations)


def assess_findings(reasoner, question, candidates):
    reviewable = []
    for result in candidates:
        if result["issue"]:
            continue
        findings = [finding for finding in result["findings"] if not finding.get("attribution_error")
                    and has_retrieved_citations(finding, result["passages"])]
        if findings:
            reviewable.append(result | {"findings": findings})

    missing = "Judge did not return a decision for this finding"
    if not reviewable:
        return {}, missing, {}
    event = {"node": "judge", "status": "reviewed"}
    try:
        event["model_called"] = True
        review = Review.model_validate(reasoner.judge(question, reviewable))
        expected = {finding["claim_id"] for result in reviewable for finding in result["findings"]}
        decisions = {decision.claim_id: decision for decision in review.decisions}
        if len(decisions) != len(review.decisions) or decisions.keys() - expected:
            raise ValueError("Judge returned duplicate or unknown claim IDs")
        return decisions, missing, event
    except (RuntimeError, TimeoutError, ValueError) as error:
        reason = str(error) or "Judge review failed"
        return {}, reason, event | {"status": "failed", "execution_error": True, "reason": reason}


def finding_verdict(finding, passages, decisions, judge_error):
    if not finding["citations"]:
        return "rejected", "Finding has no citation"
    if not has_retrieved_citations(finding, passages):
        return "rejected", "Citation is outside the retrieved evidence"
    if error := finding.get("attribution_error"):
        return "rejected", error
    decision = decisions.get(finding["claim_id"])
    if decision is None:
        return "rejected", judge_error
    if not decision.relevant_to_question:
        return "excluded", decision.reason
    return ("accepted" if decision.evidence_supported else "rejected"), decision.reason


def build_graph(search, reasoner, *, checkpointer=None, fixture=False, allow_faults=False,
                model_source_editions=frozenset(), review_enabled=True, retries_enabled=True,
                benchmark_timeout_worker=None):
    sources = search.snapshot.sources
    model_editions = frozenset(edition for edition, source in sources.items()
                               if source.demo_only == fixture
                               and (fixture or source.allow_model or edition in model_source_editions))

    def plan(state: RunState):
        scope = Scope.model_validate(state["scope"])
        fault = state.get("fault", "none")
        if fault != "none" and not (fixture and allow_faults and review_enabled):
            raise ValueError("Fault injection is only available for the enabled synthetic demo")
        eligible = {e: sources[e] for e in model_editions if scope.allows(sources[e])}
        targets = requested_editions(state["question"], scope, eligible)
        gaps = {}
        if not eligible:
            return {"batch": [], "gaps": {"scope": scope_gap(state["question"], scope)},
                    "status": "abstained", "events": [{"node": "planner", "status": "unsupported_scope"}]}
        if targets:
            eligible = {e: eligible[e] for e in targets if e in eligible}
            for edition in targets:
                if edition not in eligible:
                    gaps[edition] = f"No eligible edition of {edition} is available in this scope."
        workers = catalogue(eligible)
        if not workers:
            return {"batch": [], "gaps": gaps or {"scope": scope_gap(state["question"], scope)},
                    "status": "abstained", "events": [{"node": "planner", "status": "unsupported_scope"}]}
        try:
            proposed = reasoner.plan(state["question"], scope, workers=workers)
        except (RuntimeError, TimeoutError, ValueError) as error:
            return {"batch": [], "gaps": {"planner": str(error)}, "status": "abstained",
                    "events": [{"node": "planner", "status": "failed", "model_called": True, "execution_error": True}]}
        selected = []
        if proposed.tasks or (targets and not scope.edition):
            selected = route_tasks(proposed.tasks, state["question"], eligible, targets)
        if not targets:
            for task in proposed.tasks:
                if task.edition and task.edition not in eligible:
                    gaps[task.worker] = "The proposed edition is unavailable in this scope."
                elif not task.edition and task.worker not in workers:
                    gaps[task.worker] = "No model-approved source for this worker in the requested scope."
        tasks = [dict(task.model_dump(), task_id=f"T{number}", attempt=1, feedback="")
                 for number, task in enumerate((t for t in selected if t.worker in workers), 1)]
        if not tasks and not gaps:
            gaps["planner"] = "No supported research task was selected."
        return {"plan": tasks, "batch": tasks, "accepted": {}, "gaps": gaps,
                "missing_facts": proposed.missing_facts if scope.mode == "project_assessment" else [],
                "status": "running" if tasks else "abstained",
                "events": [{"node": "planner", "status": "complete", "tasks": tasks, "model_called": True}]}

    def dispatch(state: RunState):
        if not state["batch"]:
            return "finalize"
        return [Send(task["worker"], {"task": task, "question": state["question"],
                                      "scope": state["scope"], "fault": state.get("fault", "none")})
                for task in state["batch"]]

    def work(payload):
        task = payload["task"]
        task_id, attempt = task["task_id"], task["attempt"]
        event = {"node": task["worker"], "task_id": task_id, "attempt": attempt}
        result = dict(task, passages={}, findings=[], issue="")
        try:
            fault = payload["fault"] if task["worker"] == "safety" else "none"
            if attempt == 1 and (fault == "timeout_once" or task["worker"] == benchmark_timeout_worker):
                event["injected_fault"] = "timeout_once"
                raise TimeoutError("Injected worker timeout")
            scope = Scope.model_validate(payload["scope"]).model_copy(update={"domain": task["worker"]})
            allowed = model_editions
            if task["edition"]:
                allowed = allowed.intersection({task["edition"]})
            query = task["query"]
            if not task["edition"] or LOCATOR.search(payload["question"]):
                query = f"{payload['question']} {query}"
            if attempt == 2:
                query = payload["question"]
            elif attempt > 2:
                query = f"{payload['question']} {task['query']}"
            retrieved = search.search(query, scope, allowed_editions=allowed)
            event["retrieval_query"] = query
            event["warnings"] = retrieved["warnings"]
            evidence = {}
            for key in retrieved["result"]:
                passage = search.snapshot.passages.get(key)
                if passage and passage.edition in allowed and scope.allows(sources[passage.edition]):
                    evidence[key] = evidence_text(sources[passage.edition], passage)
            result["passages"] = evidence
            if not evidence:
                result["issue"] = "No passages retrieved within the selected sources."
            elif task.get("empty_on") and set(evidence) == set(task["empty_on"]):
                result["issue"] = "No new evidence after reformulating the search."
                result["exhausted"] = True
            else:
                event["model_called"] = True
                findings = reasoner.find(task["part"] or payload["question"], ResearchTask.model_validate(task),
                                         evidence, task["feedback"])
                result["findings"] = [finding.model_dump() for finding in findings.findings]
                if fault == "unsupported_persistent" or (fault == "unsupported_once" and attempt == 1):
                    result["findings"] = [{"text": "No fire safety review is required.",
                                           "citations": [next(iter(evidence))]}]
            if not result["findings"] and not result["issue"]:
                result["issue"] = "No supported finding from available evidence"
                result["empty_on"] = list(evidence)
        except (RuntimeError, TimeoutError, ValidationError, ValueError) as error:
            event["execution_error"] = True
            result["issue"] = str(error) or type(error).__name__
        for number, finding in enumerate(result["findings"], 1):
            finding["claim_id"] = f"{task_id}.{attempt}.{number}"
            if review_enabled and has_retrieved_citations(finding, result["passages"]):
                cited = [search.snapshot.passages[key] for key in finding["citations"]]
                if task["part"] and (len(cited) != 1 or not normalize(finding["text"])
                                     or normalize(finding["text"]) not in normalize(cited[0].text)):
                    finding["attribution_error"] = "Copy only continuous wording from one cited excerpt."
                elif error := attribution_error(finding["text"], cited, sources):
                    finding["attribution_error"] = error
        return {"history": [result], "events": [event | {
            "status": "failed" if result["issue"] else "drafted",
            "reason": result["issue"], "evidence_ids": list(result["passages"]),
        }]}

    def synthesize(state: RunState):
        # Parallel outcomes are merged by task and attempt before a single review.
        history = {(result["task_id"], result["attempt"]): result for result in state["history"]}
        draft = [history[task["task_id"], task["attempt"]] for task in state["batch"]]
        update = {"draft": draft, "events": [{"node": "synthesis", "status": "complete", "tasks": len(draft)}]}
        if not review_enabled:
            accepted = {}
            gaps = dict(state.get("gaps", {}))
            for result in draft:
                task_id = result["task_id"]
                if result["issue"]:
                    gaps[task_id] = result["issue"]
                    continue
                findings = [finding for finding in result["findings"]
                            if has_retrieved_citations(finding, result["passages"])]
                if findings:
                    accepted[task_id] = {"worker": result["worker"], "findings": findings}
                if len(findings) != len(result["findings"]):
                    gaps[task_id] = "A draft finding used missing or ineligible citations."
            update |= {"accepted": accepted, "gaps": gaps}
        return update

    def judge(state: RunState):
        candidates = state["draft"]
        decisions, judge_error, review_event = assess_findings(reasoner, state["question"], candidates)
        accepted = dict(state.get("accepted", {}))
        gaps = dict(state.get("gaps", {}))
        retries, events = [], []
        if review_event:
            events.append(review_event | {"attempt": max(result["attempt"] for result in candidates)})
        for result in candidates:
            task_id = result["task_id"]
            base_event = {"node": "judge", "task_id": task_id, "attempt": result["attempt"]}
            approved, reasons, feedback = [], [], []
            if issue := result["issue"]:
                reasons.append(issue)
                feedback.append(result["feedback"] or issue)
                events.append(base_event | {"status": "rejected", "reason": issue})
            else:
                for finding in result["findings"]:
                    verdict, reason = finding_verdict(finding, result["passages"], decisions, judge_error)
                    claim_id = finding["claim_id"]
                    event = base_event | {"claim_id": claim_id, "status": verdict, "reason": reason}
                    if assessment := decisions.get(claim_id):
                        event.update(evidence_supported=assessment.evidence_supported,
                                     relevant_to_question=assessment.relevant_to_question)
                    events.append(event)
                    if verdict == "accepted":
                        approved.append(finding)
                    elif verdict == "rejected":
                        reasons.append(reason)
                        feedback.append(f"Recheck this claim: {finding['text']}\nReview issue: {reason}")

            previous = accepted.get(task_id, {}).get("findings", [])
            previous_text = {claim_key(finding["text"]) for finding in previous}
            if approved:
                accepted[task_id] = {"worker": result["worker"], "findings": previous + approved}
            if reasons:
                gaps[task_id] = " / ".join(dict.fromkeys(reasons))
            elif task_id in gaps and all(claim_key(finding["text"]) in previous_text for finding in approved):
                # Repeating an accepted claim does not resolve the reason for a retry.
                feedback.append(result["feedback"])
            elif approved:
                gaps.pop(task_id, None)
            else:
                gaps[task_id] = "No findings answered the question for this task"

            if retries_enabled and feedback and not result.get("exhausted") and result["attempt"] < MAX_ATTEMPTS:
                retry = {key: result[key] for key in ("task_id", "worker", "query", "edition", "part")}
                if result.get("empty_on") and result["attempt"] > 1:
                    retry["empty_on"] = result["empty_on"]
                retries.append(retry | {"attempt": result["attempt"] + 1, "feedback": "\n".join(feedback)})
                events.append({"node": "recovery", "task_id": task_id, "attempt": result["attempt"] + 1,
                               "status": "retry_scheduled"})
        return {"batch": retries, "accepted": accepted, "gaps": gaps, "events": events}

    def finalize(state: RunState):
        grouped = {}
        for task_id, result in sorted(state.get("accepted", {}).items()):
            for finding in result["findings"]:
                key = (result["worker"], claim_key(finding["text"]))
                row = grouped.setdefault(key, {"task_id": task_id, "claim_id": finding["claim_id"], "topic": result["worker"],
                                               "text": finding["text"], "citations": []})
                present = {citation["evidence_id"] for citation in row["citations"]}
                row["citations"].extend(search.citation(identifier)
                                        for identifier in dict.fromkeys(finding["citations"])
                                        if identifier not in present)
        findings = list(grouped.values())
        gaps = dict(state.get("gaps", {}))
        missing_facts = list(state.get("missing_facts", []))
        topics = {t["task_id"]: t["worker"] for t in state.get("plan", [])}
        events = []
        if findings and review_enabled:
            review_input = [
                {"claim_id": finding["claim_id"], "text": finding["text"],
                 "sources": [sources[citation["edition"]].model_dump(
                     mode="json", include={"edition", "title", "instrument", "state", "authority_area", "effective_from", "effective_to"},
                     exclude_none=True,
                 ) | {"provision": citation["provision"]} for citation in finding["citations"]]}
                for finding in findings
            ]
            review_event = {"node": "report_review"}
            try:
                review_event["model_called"] = True
                review = ReportReview.model_validate(reasoner.review_report(
                    state["question"], state["scope"], review_input, gaps, missing_facts,
                ))
                known_ids = {finding["claim_id"] for finding in findings}
                conflicts = {}
                for conflict in review.conflicts:
                    pair = frozenset(conflict.claim_ids)
                    if len(pair) != 2 or not pair <= known_ids or pair in conflicts:
                        raise ValueError("Report review returned invalid or repeated conflict IDs")
                    conflicts[pair] = conflict.reason
            except (RuntimeError, TimeoutError, ValueError) as error:
                gaps["report_review"] = "Report-level verification was incomplete."
                topics["report_review"] = "report review"
                events.append(review_event | {"status": "failed", "reason": str(error), "execution_error": True})
            else:
                withheld = set().union(*conflicts)
                findings = [finding for finding in findings if finding["claim_id"] not in withheld]
                for number, (pair, reason) in enumerate(conflicts.items(), 1):
                    key = f"conflict_{number}"
                    gaps[key] = f"Conflicting findings {', '.join(sorted(pair))} were withheld. {reason}"
                    topics[key] = "contradiction"
                for number, reason in enumerate(dict.fromkeys(review.unanswered_parts), 1):
                    key = f"coverage_{number}"
                    gaps[key] = reason
                    topics[key] = "unanswered question"
                if review.missing_facts:
                    gaps["missing_facts"] = "Additional facts are needed to complete the answer."
                    topics["missing_facts"] = "missing facts"
                    missing_facts = list(dict.fromkeys([*missing_facts, *review.missing_facts]))
                events.append(review_event | {"coverage": [part.model_dump() for part in review.parts],
                               "status": "issues_found" if conflicts or
                               review.unanswered_parts or review.missing_facts else "complete",
                               "withheld_claim_ids": sorted(withheld)})
        status = ("partial" if gaps else "complete") if findings else "abstained"
        if not findings:
            # A transient failure on an earlier attempt need not explain the final outcome.
            last = {(e["node"], e.get("task_id")): e for e in state.get("events", [])
                    if e["node"] == "planner" or e.get("task_id") or e.get("model_called")}
            if any(e.get("execution_error") for e in last.values()):
                status = "failed"
        report = {"status": status, "fixture": fixture, "snapshot": search.snapshot.id, "scope": state["scope"],
                  "findings": findings, "gaps": [{"task_id": t, "topic": topics.get(t, t), "reason": reason}
                                                 for t, reason in sorted(gaps.items())],
                  "missing_facts": missing_facts}
        if details := state.get("report_details"):
            report.update({key: details[key] for key in ("title", "created_at", "provider", "model")})
            report["duration_seconds"] = round(perf_counter() - details["started_at"], 2)
        return {"report": report, "status": status, "events": [*events, {"node": "finalize", "status": status}]}

    graph = StateGraph(RunState)
    for name, node in (("plan", plan), ("synthesize", synthesize), ("finalize", finalize)):
        graph.add_node(name, node)
    for worker in ("building", "legal", "safety"):
        graph.add_node(worker, work)
        graph.add_edge(worker, "synthesize")
    graph.add_edge(START, "plan")
    graph.add_conditional_edges("plan", dispatch)
    if review_enabled:
        graph.add_node("judge", judge)
        graph.add_edge("synthesize", "judge")
        graph.add_conditional_edges("judge", dispatch)
    else:
        graph.add_edge("synthesize", "finalize")
    graph.add_edge("finalize", END)
    return graph.compile(checkpointer=checkpointer)


def run_input(question: str, scope: Scope, fault: str = "none") -> RunState:
    return {"question": question, "scope": scope.model_dump(mode="json"), "fault": fault}

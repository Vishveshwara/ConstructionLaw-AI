"""Source constraints shared by planning, retrieval and claim review."""
import json
import re

from src.agents.contracts import ResearchTask, WORKER_GOALS

# Short names for the pilot's base instruments. Never use a match to grant access.
PLANNING = "tn-town-country-planning-act-cmda"
CENTRAL = "rera-2016-central"
STATE = "tn-rera-2017-original"
BUILDING = "tncdbr-2019-original"
HOSTED_REPORT_EDITIONS = frozenset({BUILDING, CENTRAL, PLANNING, STATE})
ALIASES = {
    PLANNING: r"planning act",
    CENTRAL: r"(?:central )?rera act|central rera(?! rules)|real estate \(regulation and development\) act",
    STATE: r"(?:tamil nadu|tn) rera rules|tnrera rules|tamil nadu real estate \(regulation and development\) rules",
    BUILDING: r"tncdbr|(?:2019|original(?: tamil nadu)?|tamil nadu combined development and) building rules",
}
STATE_ACT = re.compile(r"\b(?:tamil nadu|tn) (?:rera|real estate \(regulation and development\)) act\b", re.I)
LOCATOR = re.compile(r"\b(section|rule|regulation)\s+(\d+(?:-?[a-z])?)\b", re.I)


def named_editions(text):
    words = " ".join(text.casefold().split())
    return [edition for edition, pattern in ALIASES.items() if re.search(rf"\b(?:{pattern})\b", words)]


def requested_editions(question, scope, eligible):
    """Resolve explicit names and paired central/state real estate questions."""
    if scope.edition and scope.edition not in ALIASES:
        return [scope.edition]
    text = " ".join(question.casefold().split())
    if re.search(r"\bamend(?:ed|ments?)?\b", text):
        return [scope.edition] if scope.edition else []  # A base name cannot identify an amendment.
    targets = named_editions(text)
    for edition, source in eligible.items():
        if source.title.casefold() in text and edition not in targets:
            targets.append(edition)
    if (scope.state in {None, "IN-TN"} and re.search(r"\b(buyer|promoter|allottee|rera|real estate)\b", text)
            and re.search(r"\bcentral (?:act|provision|rera)\b", text)
            and re.search(r"\b(?:tamil nadu|tn) (?:rera )?rules\b", text)):
        return list(dict.fromkeys([CENTRAL, STATE, *targets]))
    return targets or ([scope.edition] if scope.edition else [])


def catalogue(eligible):
    workers = {}
    for worker, goal in WORKER_GOALS.items():
        entries = [f"{edition} ({source.title})" for edition, source in sorted(eligible.items())
                   if source.domain == worker]
        if entries:
            workers[worker] = goal + " Available editions: " + "; ".join(entries)
    return workers


def question_parts(question, targets):
    """Keep the central remedy and the state's implementing detail separate."""
    if set(targets) != {CENTRAL, STATE}:
        return {}
    clauses = re.split(r",?\s+and\s+(?=what\b|which\b|how\b|when\b|where\b)", question, flags=re.I)
    if len(clauses) != 2:
        return {}
    central = [part for part in clauses if re.search(r"\bcentral\b", part, re.I)]
    state = [part for part in clauses if re.search(r"\b(?:tamil nadu|tn)\b", part, re.I)]
    if len(central) != 1 or len(state) != 1 or central == state:
        return {}
    # Retain the subject when the second clause refers back to the first.
    context = []
    if re.search(r"\bcomplain(?:t|ts)?\b", question, re.I):
        context.append("filing a complaint")
    if re.search(r"\binterest\b", question, re.I):
        context.append("rate of interest payable")
    suffix = f" (Subject: {', '.join(context)})" if context else ""
    return {CENTRAL: central[0] + suffix, STATE: state[0] + suffix}


def route_tasks(proposed, question, eligible, targets):
    """Bind each requested instrument once, even if the planner chose the wrong domain."""
    if targets:
        tasks = []
        parts = question_parts(question, targets)
        for edition in targets:
            if edition not in eligible:
                continue
            source = eligible[edition]
            match = next((t for t in proposed if t.edition == edition), None)
            if not match and len(targets) == 1:
                match = next((t for t in proposed if not t.edition and t.worker == source.domain), None)
            query = parts.get(edition, match.query if match else question)[:500]
            tasks.append(ResearchTask(worker=source.domain, edition=edition, query=query, part=parts.get(edition)))
        return tasks

    selected = {}
    for task in proposed:
        if task.edition:
            if task.edition not in eligible:
                continue
            task = task.model_copy(update={"worker": eligible[task.edition].domain})
        selected.setdefault((task.worker, task.edition), ResearchTask(**task.model_dump()))
    return list(selected.values())


def evidence_text(source, passage):
    metadata = source.model_dump(mode="json", include={
        "edition", "title", "state", "instrument", "authority_area", "effective_from", "effective_to",
    }, exclude_none=True)
    metadata["provision"] = passage.provision
    return json.dumps(metadata, ensure_ascii=False) + "\n" + passage.text


def attribution_error(text, cited, sources):
    """Only enforce unambiguous mismatches. Uploaded PDFs have no verified instrument metadata."""
    editions = {p.edition for p in cited}
    if not editions or any(sources[e].instrument not in {"act", "rules", "regulations"} for e in editions):
        return ""
    if STATE_ACT.search(text) and not any(sources[e].state == "IN-TN" and sources[e].instrument == "act"
                                          and "real estate" in sources[e].title.casefold() for e in editions):
        return "The citations do not establish a Tamil Nadu RERA Act. Check the instrument and jurisdiction."
    if re.search(r"\b(?:original )?(?:tamil nadu|tn) rules\b", text, re.I) and not any(
            sources[e].state == "IN-TN" and sources[e].instrument == "rules" for e in editions):
        return "The cited source is not a Tamil Nadu rules edition."
    if re.search(r"\bcentral (?:act|provision)\b", text, re.I) and not any(
            sources[e].state == "IN" and sources[e].instrument == "act" for e in editions):
        return "A central provision needs a central Act citation."
    for edition in named_editions(text):
        if edition not in editions:
            return f"The named instrument ({edition}) does not match the cited source."
    # Allow cross-references actually present in the cited text, e.g. an appeal
    # provision referring to the section governing the original decision.
    for kind, number in LOCATOR.findall(text):
        label = f"{kind} {number}"
        if not any(re.search(rf"\b{kind}\s+{number}\b", p.search_text, re.I) for p in cited):
            return f"{label} is absent from the cited headings and excerpts."
    for letter in re.findall(r"\b(?i:form)\s+['‘’]?([A-Z])\b", text):
        if not any(re.search(rf"\bform\s+['‘’]?{letter}\b", p.search_text, re.I) for p in cited):
            return f"Form {letter.upper()} is absent from the cited headings and excerpts."
    for actor in re.findall(r"\bprescribed by (?:the )?((?:state |central )?(?:authority|government|board))\b",
                            text, re.I):
        if not any(re.search(rf"\bprescribed by (?:the )?{actor}\b", " ".join(p.text.split()), re.I)
                   for p in cited):
            return "The excerpt does not identify that prescribing body. Preserve the source wording."
    # Statutory glossaries often put many different definitions in one passage.
    for number, item, term in re.findall(
            r"""\bsection\s+(\d+)\(([a-z]+)\)[^.;]{0,55}?['"‘“]([^'"’”]+)['"’”]\s+means\b""", text, re.I):
        labels = [label.casefold() for p in cited if p.provision.casefold() == f"section {number}"
                  for label in re.findall(rf"""\({item}\)\s*["“]([^"”]+)["”]\s+means\b""", p.text, re.I)]
        if labels and term.casefold() not in labels:
            return f"Section {number}({item}) defines another term. Omit unrelated definitions."
    return ""

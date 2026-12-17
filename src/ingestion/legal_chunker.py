from collections import defaultdict
from collections.abc import Callable
import re
from uuid import NAMESPACE_URL, uuid5

from src.ingestion.pdf_parser import Page
from src.schemas import Passage, Source, Span

# Gazette headings are typically followed by an em dash. Fixtures also use explicit Rule/Section headings.
HEADING = re.compile(
    r"(?m)^[ \t]*(?:(Rule|Section)\s+(\d+[A-Z]?)\b[^\n]*|"
    r"(\d+[A-Z]?)\.\s+[A-Z][^\n]{2,180}?(?:[.—–]\s*[—–]|[—–]))"
)
GAZETTE_SECTION = re.compile(r"(?m)^[ \t]*(?:[^\n]{1,40}?[ \t]{3,})?(\d{1,3})\.[ \t]+(?=\(\d+\)|[A-Z])")
NUMBERED_HEADING = re.compile(r"(?m)^[ \t]*(\d{1,3})[ \t]*([A-Z]?)\.[ \t]+(?=[A-Z]|\(1\)[ \t]+)")
GAZETTE_ATTACHMENT = re.compile(
    r"""(?im)^[ \t]*(form|annexure)[ \t]+['"‘’“”]?([a-z])['"‘’“”]?[ \t]*$"""
)
COMPILED_ACT_SECTION = re.compile(
    r"(?m)^[ \t]*(\d{1,3})(?:[ \t]*[-–][ \t]*([A-Z]+))?\.[ \t]+(?=[A-Za-z]|\(\d+\))"
)
DECIMAL_HEADING = re.compile(r"(?m)^[ \t]*(\d+(?:\.\d+)+)[ \t]+[A-Z][^\n]*")
ANNEX = re.compile(
    r"(?im)^[ \t]*((?:annexure|appendix)(?:[ \t]*[-–][ \t]*|[ \t]+)[A-Z\d]+)"
    r"(?:[ \t]*\[See[^\n]*)?[ \t]*$"
)
BREAK = re.compile(r"\n\s*\n|(?<=[.!?])\s+|\n")
Strategy = str


def _windows(text: str, budget: int, overlap: int, count: Callable[[str], int], strategy: Strategy):
    start = 0
    breaks = [match.end() for match in BREAK.finditer(text)] if strategy != "fixed" else []
    while start < len(text):
        if count(text[start:]) <= budget:
            yield start, len(text)
            return
        low, high = start + 1, min(len(text), start + budget * 24)
        while low <= high:
            middle = (low + high) // 2
            if count(text[start:middle]) <= budget:
                low = middle + 1
            else:
                high = middle - 1
        end = high
        if end <= start:
            raise ValueError("Token budget too small for passage text")
        if breaks:
            end = next((b for b in reversed(breaks) if start + (end - start) * 0.65 <= b <= end), end)
        if count(text[start:end]) > budget:
            raise ValueError("Passage exceeds token budget")
        yield start, end
        next_start = end
        while next_start > start + 1 and count(text[next_start - 1:end]) <= overlap:
            next_start -= 1
        start = next_start


def chunk_pages(
    source: Source,
    digest: str,
    pages: list[Page],
    count: Callable[[str], int],
    strategy: Strategy = "legal",
    budget: int = 400,
    overlap: int = 60,
) -> list[Passage]:
    if strategy not in {"legal", "recursive", "fixed"} or not 0 <= overlap < budget:
        raise ValueError("Invalid chunk strategy or overlap")
    groups: dict[tuple[str, int], list[tuple[Page, int, int]]] = defaultdict(list)
    provision, group_id = source.target_provision or "Preamble", 0
    default_kind = {"act": "Section", "regulations": "Regulation"}.get(source.instrument, "Rule")
    last_section = 0
    last_suffix = ""
    container = ""
    for page in pages:
        headings = []
        if strategy == "legal" and not source.target_provision:
            annexes = list(ANNEX.finditer(page.text))
            attachments = []
            if source.layout in {"numbered_forms", "numbered_gazette"}:
                attachments = [m for m in GAZETTE_ATTACHMENT.finditer(page.text)
                               if source.layout == "numbered_gazette" or m.group(1).lower() == "form"]
            if source.layout in {"numbered", "numbered_forms", "numbered_gazette", "compiled_act"} and not container:
                end = min((m.start() for m in annexes + attachments), default=len(page.text))
                pattern = COMPILED_ACT_SECTION if source.layout == "compiled_act" else NUMBERED_HEADING
                for heading in pattern.finditer(page.text, 0, end):
                    number, suffix = heading.groups()
                    suffix = suffix or ""
                    number = int(number)
                    next_number = number == last_section + 1 and not suffix
                    next_suffix = number == last_section and bool(suffix) and suffix > last_suffix
                    if next_number or next_suffix:
                        suffix_label = f"-{suffix}" if suffix and source.layout == "compiled_act" else suffix
                        headings.append((heading.start(), f"{default_kind} {number}{suffix_label}", False))
                        last_section, last_suffix = number, suffix
            elif source.layout == "decimal":
                for heading in DECIMAL_HEADING.finditer(page.text):
                    if re.search(r"\.{3,}\s*\d+\s*$", heading.group()):
                        continue  # Ignore table-of-contents entries.
                    headings.append((heading.start(), f"Clause {heading.group(1)}", False))
            elif source.layout in {"default", "central_gazette_act"}:
                for heading in HEADING.finditer(page.text):
                    kind, explicit, implicit = heading.groups()
                    if source.instrument == "act" and not kind:
                        continue
                    headings.append((heading.start(), f"{kind or default_kind} {explicit or implicit}", False))
            if source.instrument == "act" and source.layout in {"default", "central_gazette_act"}:
                for heading in GAZETTE_SECTION.finditer(page.text):
                    number = int(heading.group(1))
                    if number == last_section + 1:
                        headings.append((heading.start(), f"Section {number}", False))
                        last_section = number
            for heading in annexes:
                if not any(m.start() == heading.start() for m in attachments):
                    headings.append((heading.start(), " ".join(heading.group(1).split()), True))
            for heading in attachments:
                headings.append((heading.start(), f"{heading.group(1).title()} {heading.group(2).upper()}", True))
        start = 0
        for offset, label, is_container in sorted(headings):
            if offset > start:
                groups[provision, group_id].append((page, start, offset))
            if is_container:
                container = label
            provision = f"{container} / {label}" if container and not is_container else label
            group_id += 1
            start = offset
        groups[provision, group_id].append((page, start, len(page.text)))
    passages = []
    for (provision, _), sections in groups.items():
        offsets = []
        content = ""
        for page, start, end in sections:
            offsets.append((len(content), page, start, end))
            content += page.text[start:end] + "\n"
        heading_budget = budget - count(provision + "\n") - 2
        if heading_budget <= 0:
            raise ValueError("Provision heading exceeds token budget")
        for start, end in _windows(content, heading_budget, min(overlap, heading_budget - 1), count, strategy):
            spans = []
            for base, page, left, right in offsets:
                first = left + max(start - base, 0)
                last = left + min(end - base, right - left)
                if first < last and page.text[first:last].strip():
                    spans.append(Span(pdf_page=page.number, printed_page=page.printed, start=first,
                                      end=last, text=page.text[first:last]))
            if spans:
                locator = ",".join(f"{s.pdf_page}/{s.start}/{s.end}" for s in spans)
                key = f"{source.edition}/{digest}/v2/{strategy}/{budget}/{overlap}/{provision}/{locator}"
                passages.append(Passage(id=str(uuid5(NAMESPACE_URL, key)), edition=source.edition,
                                        provision=provision, spans=spans))
    return passages

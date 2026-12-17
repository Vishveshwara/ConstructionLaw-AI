from dataclasses import dataclass
from pathlib import Path
import re

import pymupdf


@dataclass(frozen=True)
class Page:
    number: int
    printed: str | None
    text: str


def parse_pdf(path: Path, pdf_pages: tuple[int, int] | None = None, *,
              layout: str = "default") -> tuple[list[Page], list[str]]:
    if path.stat().st_size > 50 * 1024 * 1024:
        raise ValueError(f"{path.name} exceeds 50 MiB")
    pages = []
    warnings = []
    with pymupdf.open(path) as document:
        if not document.is_pdf or document.needs_pass or len(document) > 1500:
            raise ValueError(f"{path.name} must be an unencrypted PDF of at most 1500 pages")
        first, last = pdf_pages or (1, len(document))
        if not 1 <= first <= last <= len(document):
            raise ValueError(f"Page range {first}–{last} is outside {path.name}")
        has_labels = bool(document.get_page_labels())
        for index in range(first - 1, last):
            page = document[index]
            number = page.number + 1
            clip = None
            if layout == "central_gazette_act":
                # The pinned central Gazette's 612-point pages alternate left/right
                # marginal captions. Sorting the entire page splices them into clauses.
                if abs(page.rect.width - 612) > 1:
                    raise ValueError("Unexpected page width for the central Gazette layout")
                clip = pymupdf.Rect(120, 0, 491, page.rect.height)
            text = page.get_text(sort=True, clip=clip)
            if len(text.strip()) < 30 and page.get_images():
                try:
                    ocr = page.get_textpage_ocr(language="eng", dpi=200, full=True)
                    text = page.get_text(textpage=ocr, sort=True)
                except (RuntimeError, ValueError) as error:
                    warnings.append(f"PDF page {number}: OCR unavailable ({error})")
                else:
                    # OCR can change legal thresholds or units. Exclude until transcribed and reviewed.
                    warnings.append(f"PDF page {number}: OCR extracted {len(text)} characters; review required")
                continue
            if not text.strip():
                warnings.append(f"PDF page {number}: no usable text")
                continue
            printed = page.get_label() if has_labels else None
            if not printed:
                header = re.search(r"\b(\d+)\s+TAMIL NADU GOVERNMENT GAZETTE|"
                                   r"TAMIL NADU GOVERNMENT GAZETTE(?: EXTRAORDINARY)?\s+(\d+)\b",
                                   "\n".join(text.splitlines()[:4]), re.IGNORECASE)
                if header:
                    printed = header.group(1) or header.group(2)
            pages.append(Page(number, printed, text))
    return pages, warnings

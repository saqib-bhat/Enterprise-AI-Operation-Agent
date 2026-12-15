from __future__ import annotations
from pathlib import Path
from typing import List, Dict
from pypdf import PdfReader


def join_wrapped_pdf_lines(text: str) -> str:
    """Join visual line wraps while retaining sentence and paragraph breaks."""
    lines = text.splitlines()
    joined: List[str] = []

    for line in lines:
        line = line.strip()
        if not line:
            if joined and joined[-1]:
                joined.append("")
            continue

        previous = joined[-1] if joined else ""
        continues_sentence = (
            previous
            and previous[-1] not in ".!?"
            and (
                line[0].islower()
                or (
                    len(line.split()) == 1
                    and line.endswith((".", ","))
                    and line[0].isupper()
                    and not line.isupper()
                )
            )
        )
        if continues_sentence:
            joined[-1] = f"{previous} {line}"
        else:
            joined.append(line)

    return "\n".join(joined).strip()


def _normalize_pdf_text(text: str) -> str:
    """Normalize whitespace and repair common UTF-8/Latin-1 artifacts."""
    if not text:
        return ""

    try:
        repaired = text.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        repaired = text

    replacements = {
        "â€“": "-",
        "â€”": "-",
        "â€™": "'",
        "â€œ": '"',
        "â€\x9d": '"',
        "â€¦": "...",
        "â¯": " ",
        "Ã—": "x",
        "Â": "",
    }
    for source, replacement in replacements.items():
        repaired = repaired.replace(source, replacement)

    lines = [line.strip() for line in repaired.splitlines()]
    return "\n".join(lines).strip()



def extract_text_from_pdf(path: Path) -> List[Dict]:
    """Extract text from each page of a PDF; return list of dicts with filename, page_number, text."""
    results = []
    try:
        reader = PdfReader(str(path))
        for i, page in enumerate(reader.pages, start=1):
            try:
                text = _normalize_pdf_text(page.extract_text() or "")
            except Exception:
                text = ""
            results.append({"source": path.name, "page": i, "text": text})
    except Exception:
        # return empty for error but preserve filename
        results.append({"source": path.name, "page": None, "text": ""})
    return results


def ingest_documents(folder: Path) -> List[Dict]:
    folder = Path(folder)
    docs: List[Dict] = []
    if not folder.exists():
        return docs
    for fp in sorted(folder.iterdir()):
        if fp.suffix.lower() != ".pdf":
            continue
        extracted = extract_text_from_pdf(fp)
        docs.extend(extracted)
    return docs

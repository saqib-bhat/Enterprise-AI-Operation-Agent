"""Turn the policy sources in data/policies into the PDFs in data/documents."""
from __future__ import annotations

from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

SOURCES = Path("data/policies")
DOCUMENTS = Path("data/documents")


def build(source: Path, target: Path) -> None:
    styles = getSampleStyleSheet()
    story = [Paragraph("Sample policy document for the demonstration company.", styles["Italic"])]
    for line in source.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            story.append(Paragraph(escape(line[2:]), styles["Title"]))
        elif line[:1].isdigit():
            story.append(Paragraph(escape(line), styles["Heading2"]))
        elif line.strip():
            story += [Paragraph(escape(line), styles["BodyText"]), Spacer(1, 4)]
    # invariant=1 leaves out the build time, so an unchanged source gives an identical file.
    SimpleDocTemplate(str(target), pagesize=A4, title=source.stem, invariant=1).build(story)


def main() -> None:
    for source in sorted(SOURCES.glob("*.md")):
        build(source, DOCUMENTS / f"{source.stem}.pdf")
        print(f"Built {source.stem}.pdf")


if __name__ == "__main__":
    main()

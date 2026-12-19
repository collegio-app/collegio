"""Tekst per slide uit PDF en PowerPoint (.pptx). Sprekersnotities in .pptx gaan mee."""

from __future__ import annotations

import re
from pathlib import Path


def _schoon(t: str) -> str:
    t = t.replace("­", "")              # zachte afbreekstreepjes
    t = re.sub(r"-\n(?=[a-zà-ÿ])", "", t)     # afgebroken woorden aan regeleinde
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return t.strip()


def lees_pdf(pad: Path) -> list[tuple[int, str, str]]:
    import pymupdf as fitz

    uit = []
    with fitz.open(pad) as doc:
        for i, pagina in enumerate(doc, start=1):
            uit.append((i, _schoon(pagina.get_text("text")), ""))
    return uit


def _lees_pptx_xml(pad: Path) -> list[tuple[int, str, str]]:
    """Terugval: alleen de tekst uit de slide-XML lezen. Werkt ook als er beschadigde media
    (bijv. een kapot geluidsfragment) in het bestand zitten, want die worden niet geopend."""
    import html
    import zipfile
    with zipfile.ZipFile(pad) as z:
        namen = [n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)]
        namen.sort(key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))
        uit = []
        for i, naam in enumerate(namen, start=1):
            xml = z.read(naam).decode("utf-8", "ignore")
            alineas = []
            for para in re.findall(r"<a:p>.*?</a:p>|<a:p .*?</a:p>", xml, re.DOTALL):
                tekst = "".join(html.unescape(t) for t in re.findall(r"<a:t>(.*?)</a:t>", para, re.DOTALL))
                if tekst.strip():
                    alineas.append(tekst)
            uit.append((i, _schoon("\n".join(alineas)), ""))
    return uit


def lees_pptx(pad: Path) -> list[tuple[int, str, str]]:
    from pptx import Presentation

    try:
        prs = Presentation(str(pad))
    except Exception:
        return _lees_pptx_xml(pad)
    uit = []
    for i, slide in enumerate(prs.slides, start=1):
        delen = []
        for vorm in slide.shapes:
            if vorm.has_text_frame:
                delen.append(vorm.text_frame.text)
            elif getattr(vorm, "has_table", False) and vorm.has_table:
                for rij in vorm.table.rows:
                    delen.append(" | ".join(c.text for c in rij.cells))
        notities = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notities = _schoon(slide.notes_slide.notes_text_frame.text)
        uit.append((i, _schoon("\n".join(delen)), notities))
    return uit


def lees_docx(pad: Path) -> list[tuple[int, str, str]]:
    """Platte tekst uit een Word-bestand (voor oude tentamens). Eén 'pagina'."""
    import html
    import zipfile
    with zipfile.ZipFile(pad) as z:
        xml = z.read("word/document.xml").decode("utf-8", "ignore")
    alineas = []
    for p in re.split(r"</w:p>", xml):
        p = re.sub(r"<w:tab/>", "\t", p)
        p = re.sub(r"<w:br/>", "\n", p)
        tekst = html.unescape(re.sub(r"<[^>]+>", "", p)).strip()
        if tekst:
            alineas.append(tekst)
    return [(1, "\n".join(alineas), "")]


def lees_tekst(pad: Path, max_tekens: int = 3000) -> list[tuple[int, str, str]]:
    """Platte tekst of Markdown (bijv. een uit Canvas overgenomen pagina): één 'pagina' per kopje,
    lange stukken opgeknipt, zodat verwijzingen als [W0-S4 p3] naar een overzichtelijk stuk wijzen."""
    tekst = pad.read_text(encoding="utf-8", errors="replace")
    stukken = [st.strip() for st in re.split(r"(?m)^(?=#{1,3} )", tekst) if st.strip()]
    paginas: list[str] = []
    for st in stukken:
        while len(st) > max_tekens:
            knip = st.rfind("\n", 0, max_tekens)
            knip = knip if knip > max_tekens // 2 else max_tekens
            paginas.append(st[:knip].strip())
            st = st[knip:].strip()
        if st:
            paginas.append(st)
    return [(i, t, "") for i, t in enumerate(paginas, start=1)]


def lees_slides(pad: Path) -> list[tuple[int, str, str]]:
    """Lijst van (slidenummer, tekst, notities)."""
    ext = pad.suffix.lower()
    if ext == ".pdf":
        return lees_pdf(pad)
    if ext == ".pptx":
        return lees_pptx(pad)
    if ext == ".docx":
        return lees_docx(pad)
    if ext in (".md", ".txt"):
        return lees_tekst(pad)
    raise ValueError(f"Onbekend slideformaat: {ext} (gebruik .pdf of .pptx; oude .ppt eerst opslaan als .pptx of PDF)")

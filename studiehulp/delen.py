"""Deelversie van samenvattingen: voor klasgenoten zonder Studiehulp.

Zonder markeringen, notities en transcripten. Bronverwijzingen als [W3-A1 47:12] betekenen voor een ander niets,
dus die worden leesbaar gemaakt ("college week 3, 47:12") of weggelaten. Uitvoer: PDF of een losse webpagina.
"""
from __future__ import annotations

import html as html_mod
import re
import sqlite3
from datetime import date

import markdown as md

from .veilig import schoon_html

from . import db
from .materiaal import HAAK_RE

NIET_COLLEGE = re.compile(r"(opdracht\w*|werkcollege|oefenvra\w*|oefencasus|modelantwoord|responsie|syllabus|antwoord\w*|"
                          r"topic.?tree|weekschema|jurisprudentiebundel|webcast)", re.I)
MAANDEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober", "november", "december"]


def _vandaag() -> str:
    d = date.today()
    return f"{d.day} {MAANDEN[d.month - 1]} {d.year}"


def _kort(titel: str) -> str:
    t = re.sub(r"\.(pdf|pptx|docx|mp4|m4a|mp3)$", "", titel or "", flags=re.I)
    t = re.sub(r"\s*\[[0-9a-f]{8}\]$", "", t)
    return t if len(t) <= 45 else t[:42].rstrip() + "…"


def _bronlabels(con: sqlite3.Connection, vak_id: int) -> dict[str, tuple[str, str]]:
    """code -> (basislabel, eenheid) bijv. 'W3-S1' -> ('slides week 3', 'p.')"""
    uit: dict[str, tuple[str, str]] = {}
    for b in con.execute("SELECT code, soort, week, titel FROM bronnen WHERE vak_id = ?", (vak_id,)):
        wk = f"week {b['week']}" if b["week"] else ""
        if b["soort"] == "audio":
            soort = "gastcollege" if re.match(r"\s*gastcollege", b["titel"] or "", re.I) else "webcast" if re.search(r"webcast", b["titel"] or "", re.I) else "college"
            uit[b["code"]] = (f"{soort} {wk}".strip() if wk else _kort(b["titel"]), "")
        else:
            m = NIET_COLLEGE.search(b["titel"] or "")
            if not b["week"]:
                naam = m.group(1).lower() if m else _kort(b["titel"])
            else:
                naam = f"{m.group(1).lower() if m else 'slides'} {wk}"
            uit[b["code"]] = (naam, "p.")
    for t in con.execute("SELECT code, titel FROM toetsen WHERE vak_id = ?", (vak_id,)):
        uit[t["code"]] = (f"oefentoets ({_kort(t['titel'])})", "p.")
    return uit


def leesbare_bronnen(tekst: str, labels: dict[str, tuple[str, str]], modus: str = "leesbaar") -> str:
    """Vervangt [W3-A1 47:12; W3-S1 p14] door '(college week 3, 47:12; slides week 3, p. 14)' of laat ze weg."""
    def vervang(m: re.Match) -> str:
        if modus == "weg":
            return ""
        groepen: dict[str, list[str]] = {}
        for stuk in re.split(r"[;,]", m.group(1)):
            v = db.VERWIJZING_RE.search(stuk)
            if not v:
                continue
            code = v.group(1).upper()
            basis, eenheid = labels.get(code, (code, "p."))
            detail = v.group(2) or (f"{eenheid} {v.group(3)}".strip() if v.group(3) else "")
            lijst = groepen.setdefault(basis, [])
            if detail and detail not in lijst:
                lijst.append(detail)
        if not groepen:
            return m.group(0)
        delen = []
        for basis, details in groepen.items():
            if details and all(d.startswith("p.") for d in details) and len(details) > 1:
                details = ["p. " + ", ".join(d[3:] for d in details)]
            delen.append(basis + (", " + ", ".join(details) if details else ""))
        return f'<span class="bron">({html_mod.escape("; ".join(delen))})</span>'
    uit = HAAK_RE.sub(vervang, tekst)
    if modus == "weg":
        uit = re.sub(r"[ \t]+([.,;:!?)])", r"\1", uit)      # spatie voor leesteken die overblijft
        uit = re.sub(r"[ \t]{2,}", " ", uit)
    return uit


def _render(tekst: str) -> str:
    tekst = re.sub(r"(\n>[^\n]*)\n\s*\n(?=> \*\*(?:Aanvulling|Tentamentip))", r"\1\n\n<!-- -->\n\n", tekst)
    h = md.markdown(tekst, extensions=["tables", "sane_lists", "fenced_code"])
    h = re.sub(r"<blockquote>(\s*<p><strong>Aanvulling)", r'<blockquote class="aanvulling">\1', h)
    h = re.sub(r"<blockquote>(\s*<p><strong>Tentamentip)", r'<blockquote class="tip">\1', h)
    return schoon_html(h)   # wat je deelt, opent bij een ander: geen scripts erin


def _titel(niveau: str, sleutel: str) -> str:
    return {"week": f"Week {sleutel}", "totaal": "Totaalsamenvatting"}.get(niveau, "Jurisprudentie" if sleutel == "Jurisprudentie" else sleutel)


def _volgorde(r) -> tuple:
    return ({"totaal": 0, "onderwerp": 1 if r["sleutel"] == "Jurisprudentie" else 2, "week": 3}[r["niveau"]],
            int(r["sleutel"]) if r["niveau"] == "week" and str(r["sleutel"]).isdigit() else 0, str(r["sleutel"]))


def bouw(con: sqlite3.Connection, vak_naam: str, niveau: str, sleutel: str = "", versie: int = 0,
         bronnen: str = "leesbaar") -> tuple[str, str, str]:
    """Geeft (bestandsnaam zonder extensie, documenttitel, body-html). niveau 'alles' bundelt alle samenvattingen."""
    vak = db.vak_of_fout(con, vak_naam)
    labels = _bronlabels(con, vak["id"])
    if niveau == "alles":
        rijen = con.execute("""SELECT s.* FROM samenvattingen s JOIN (SELECT niveau, sleutel, MAX(versie) v FROM samenvattingen
                               WHERE vak_id = ? GROUP BY niveau, sleutel) m ON m.niveau = s.niveau AND m.sleutel = s.sleutel AND m.v = s.versie
                               WHERE s.vak_id = ?""", (vak["id"], vak["id"])).fetchall()
        rijen = sorted(rijen, key=_volgorde)
        if not rijen:
            raise ValueError(f"{vak['naam']} heeft nog geen samenvattingen.")
        titel = f"{vak['naam']}: alle samenvattingen"
        bestand = f"{vak['naam']} - samenvattingen"
    else:
        if niveau == "totaal":
            sleutel = "totaal"
        q = "SELECT * FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=?" + (" AND versie=?" if versie else "") + " ORDER BY versie DESC LIMIT 1"
        r = con.execute(q, (vak["id"], niveau, str(sleutel), *([versie] if versie else []))).fetchone()
        if not r:
            raise ValueError("Deze samenvatting bestaat niet (meer).")
        rijen = [r]
        titel = f"{vak['naam']}: {_titel(niveau, str(sleutel)).lower() if niveau == 'totaal' else _titel(niveau, str(sleutel))}"
        bestand = f"{vak['naam']} - {_titel(niveau, str(sleutel))}"

    heeft_aanvulling = any("**Aanvulling" in r["inhoud"] for r in rijen)
    kop = (f'<div class="titelblok"><div class="vak">{html_mod.escape(vak["naam"])}</div>'
           f'<h1 class="doc">{html_mod.escape(titel.split(": ", 1)[-1][:1].upper() + titel.split(": ", 1)[-1][1:])}</h1>'
           f'<div class="meta">Samenvatting van colleges, slides en studiemateriaal · {_vandaag()}</div>'
           + ('<div class="uitleg">Paarse blokken (<b>Aanvulling</b>) komen niet uit het collegemateriaal maar zijn extra uitleg; '
              'controleer die zo nodig in de literatuur.' + (' Tussen haakjes staat waar iets vandaan komt.' if bronnen == "leesbaar" else "") + '</div>'
              if heeft_aanvulling or bronnen == "leesbaar" else "")
           + "</div>")
    delen = []
    for i, r in enumerate(rijen):
        inhoud = leesbare_bronnen(r["inhoud"], labels, bronnen)
        h = _render(inhoud)
        if niveau == "alles":
            h = f'<div class="hoofdstuk{" nieuw" if i else ""}"><div class="hst">{html_mod.escape(_titel(r["niveau"], str(r["sleutel"])))}</div>{h}</div>'
        delen.append(h)
    return re.sub(r'[\\/:*?"<>|]', "-", bestand), titel, kop + "\n".join(delen)


CSS = """
  body { font-family: Georgia, 'Times New Roman', serif; font-size: 11pt; line-height: 1.55; color: #1b2330; }
  h1, h2, h3, h4, .vak, .meta, .uitleg, .hst, table, .bron { font-family: 'Segoe UI', Helvetica, Arial, sans-serif; }
  h1 { font-size: 19pt; margin: 14pt 0 8pt; line-height: 1.2; }
  h1.doc { font-size: 24pt; margin: 4pt 0 6pt; }
  h2 { font-size: 14pt; margin: 16pt 0 6pt; color: #1d4fd8; }
  h3 { font-size: 12pt; margin: 12pt 0 4pt; }
  h4 { font-size: 11pt; margin: 10pt 0 4pt; }
  p { margin: 0 0 7pt; }
  ul, ol { margin: 0 0 7pt; padding-left: 18pt; }
  li { margin-bottom: 2pt; }
  .titelblok { border-bottom: 1.5pt solid #1d4fd8; padding-bottom: 10pt; margin-bottom: 16pt; }
  .vak { font-size: 10pt; font-weight: bold; color: #1d4fd8; text-transform: uppercase; letter-spacing: 1pt; }
  .meta { font-size: 9.5pt; color: #667085; }
  .uitleg { font-size: 9pt; color: #667085; margin-top: 6pt; }
  .hst { font-size: 9.5pt; font-weight: bold; color: #667085; text-transform: uppercase; letter-spacing: 1pt; margin-top: 6pt; }
  .bron { font-size: 8.5pt; color: #8a93a3; }
  blockquote { margin: 8pt 0; padding: 6pt 10pt; background-color: #f2f4f7; }
  blockquote.aanvulling { background-color: #f3effe; }
  blockquote.tip { background-color: #fff6e0; }
  blockquote p { margin: 0 0 4pt; }
  table { border-collapse: collapse; margin: 8pt 0; font-size: 9.5pt; }
  th, td { border: 0.6pt solid #d0d5dd; padding: 3pt 6pt; text-align: left; vertical-align: top; }
  th { background-color: #f2f4f7; }
  code { font-family: Consolas, monospace; font-size: 9.5pt; }
  hr { border: 0; border-top: 0.6pt solid #d0d5dd; margin: 12pt 0; }
"""


def als_html(titel: str, body: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="nl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html_mod.escape(titel)}</title>
<style>{CSS}
  body {{ max-width: 760px; margin: 40px auto; padding: 0 24px; font-size: 17px; }}
  .hoofdstuk.nieuw {{ margin-top: 48px; border-top: 1px solid #e3e7ee; padding-top: 24px; }}
  @media print {{ body {{ margin: 0; max-width: none; font-size: 11pt; }} .hoofdstuk.nieuw {{ page-break-before: always; border: 0; }} }}
</style></head><body>
{body}
</body></html>"""


def als_pdf(titel: str, body: str) -> bytes:
    """HTML naar PDF met PyMuPDF (A4, paginanummers). Geen browser nodig."""
    import io

    import pymupdf
    # elk nieuw hoofdstuk op een nieuwe pagina
    delen = re.split(r'(?=<div class="hoofdstuk nieuw">)', body)
    buf = io.BytesIO()
    schrijver = pymupdf.DocumentWriter(buf)
    a4 = pymupdf.paper_rect("a4")
    vak = a4 + (56, 60, -56, -64)
    for deel in delen:
        story = pymupdf.Story(html=deel, user_css=CSS)
        meer = True
        while meer:
            dev = schrijver.begin_page(a4)
            meer, _ = story.place(vak)
            story.draw(dev)
            schrijver.end_page()
    schrijver.close()
    doc = pymupdf.open("pdf", buf.getvalue())
    n = doc.page_count
    for i, pagina in enumerate(doc, 1):
        voet = f"{titel}  ·  {i} / {n}"
        pagina.insert_text((56, a4.height - 34), voet, fontsize=8, fontname="helv", color=(0.55, 0.58, 0.64))
    doc.set_metadata({"title": titel, "creator": "Collegio"})
    return doc.tobytes(garbage=3, deflate=True)

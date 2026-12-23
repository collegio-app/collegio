"""Leeskant: materiaal ophalen, zoeken, bronnen tonen, samenvattingen en oefenvragen.

De MCP-server en de opdrachtregel gebruiken allebei deze functies. Alles geeft Markdown terug.

Bronverwijzingen hebben één vaste vorm, zodat ze te controleren en terug te vinden zijn:
    [W3-A1 47:12]   = week 3, audio 1, op 47 min 12 s
    [W3-S1 p14]     = week 3, slidedeck 1, slide 14
Meerdere in één haak mag: [W3-A1 47:12; W3-S1 p14]
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from . import db
from .config import Config

ONZEKER = 0.05  # onder deze gelijkenisscore is de slidekoppeling twijfelachtig


# ---------------------------------------------------------------- overzicht

def overzicht(con: sqlite3.Connection) -> str:
    vakken = con.execute("SELECT * FROM vakken ORDER BY naam").fetchall()
    if not vakken:
        return ("Nog geen vakken. Zet bestanden in de inbox (inbox/<Vak>/Week 3/...) en draai de verwerking, "
                "of maak een vak aan.")
    regels = []
    for v in vakken:
        regels.append(f"## {v['naam']}" + (f" (Canvas {v['canvas_course_id']})" if v["canvas_course_id"] else ""))
        bronnen = con.execute("SELECT * FROM bronnen WHERE vak_id = ? ORDER BY week, code", (v["id"],)).fetchall()
        huidige_week = None
        for b in bronnen:
            if b["week"] != huidige_week:
                huidige_week = b["week"]
                regels.append(f"- **Week {b['week'] or 'onbekend'}**")
            extra = f", {db.fmt_tijd(b['duur'])}" if b["duur"] else ""
            status = "" if b["status"] == "klaar" else f" — *{b['status']}*" + (f": {b['fout']}" if b["fout"] else "")
            regels.append(f"  - {b['code']}: {b['titel']} ({b['soort']}{extra}){status}")
        toetsen = con.execute("SELECT code, titel FROM toetsen WHERE vak_id = ? ORDER BY id", (v["id"],)).fetchall()
        if toetsen:
            regels.append("- Oefentoetsen: " + "; ".join(f"{t['code']} = {t['titel']}" for t in toetsen))
        sv = con.execute(
            """SELECT niveau, sleutel, MAX(versie) v FROM samenvattingen WHERE vak_id = ?
               GROUP BY niveau, sleutel ORDER BY niveau, sleutel""", (v["id"],)).fetchall()
        if sv:
            regels.append("- Samenvattingen: " + ", ".join(f"{r['niveau']} {r['sleutel']} (v{r['v']})" for r in sv))
        ow = [r["naam"] for r in con.execute("SELECT naam FROM onderwerpen WHERE vak_id = ? ORDER BY id", (v["id"],))]
        if ow:
            regels.append("- Onderwerpen: " + "; ".join(ow))
        nv = con.execute("SELECT COUNT(*) FROM vragen WHERE vak_id = ?", (v["id"],)).fetchone()[0]
        if nv:
            regels.append(f"- Oefenvragen: {nv}")
        regels.append("")
    return "\n".join(regels)


# ---------------------------------------------------------------- weekmateriaal

def _slide_kop(tekst: str, max_len: int = 90) -> str:
    eerste = next((r.strip() for r in tekst.splitlines() if r.strip()), "(geen tekst op slide)")
    return eerste if len(eerste) <= max_len else eerste[: max_len - 1] + "…"


def _week_tekst(con: sqlite3.Connection, vak: sqlite3.Row, week: int, blok_seconden: int = 60) -> list[str]:
    """Geeft het materiaal als lijst alinea's (om later in delen te knippen)."""
    alinea: list[str] = [f"# {vak['naam']} — week {week}"]
    bronnen = con.execute(
        "SELECT * FROM bronnen WHERE vak_id = ? AND week = ? ORDER BY soort, code", (vak["id"], week)).fetchall()
    if not bronnen:
        return alinea + ["(Geen materiaal voor deze week.)"]
    niet_klaar = [b for b in bronnen if b["status"] != "klaar"]
    if niet_klaar:
        alinea.append("Let op, nog niet verwerkt: " + ", ".join(f"{b['code']} ({b['status']})" for b in niet_klaar))
    alinea.append("Bronnen: " + "; ".join(f"{b['code']} = {b['titel']}" for b in bronnen))

    slide_info = {r["id"]: r for r in con.execute(
        """SELECT s.id, s.nr, s.tekst, b.code FROM slides s JOIN bronnen b ON b.id = s.bron_id
           WHERE b.vak_id = ? AND b.week = ?""", (vak["id"], week))}

    for b in (x for x in bronnen if x["soort"] == "audio" and x["status"] == "klaar"):
        alinea.append(f"## Transcript {b['code']} — {b['titel']} ({db.fmt_tijd(b['duur'] or 0)})")
        rijen = con.execute(
            """SELECT g.start, g.tekst, k.slide_id, k.score FROM segmenten g
               LEFT JOIN koppelingen k ON k.segment_id = g.id WHERE g.bron_id = ? ORDER BY g.start""",
            (b["id"],)).fetchall()
        huidige_slide, buffer, buffer_start = None, [], None

        def leeg() -> None:
            if buffer:
                alinea.append(f"[{b['code']} {db.fmt_tijd(buffer_start)}] " + " ".join(buffer))

        for r in rijen:
            if r["slide_id"] is not None and r["slide_id"] != huidige_slide:
                leeg()
                buffer, buffer_start = [], None
                huidige_slide = r["slide_id"]
                s = slide_info.get(huidige_slide)
                if s:
                    twijfel = " (koppeling onzeker)" if r["score"] < ONZEKER else ""
                    alinea.append(f"▸ Slide [{s['code']} p{s['nr']}]: {_slide_kop(s['tekst'])}{twijfel}")
            if buffer_start is None:
                buffer_start = r["start"]
            buffer.append(r["tekst"])
            if r["start"] - buffer_start >= blok_seconden:
                leeg()
                buffer, buffer_start = [], None
        leeg()

    for b in (x for x in bronnen if x["soort"] == "slides" and x["status"] == "klaar"):
        alinea.append(f"## Slidetekst {b['code']} — {b['titel']}")
        for s in con.execute("SELECT * FROM slides WHERE bron_id = ? ORDER BY nr", (b["id"],)):
            tekst = s["tekst"] or "(geen tekst, mogelijk alleen afbeelding)"
            notitie = f"\n  Notities: {s['notities']}" if s["notities"] else ""
            alinea.append(f"[{b['code']} p{s['nr']}] {tekst}{notitie}")
    return alinea


def week_materiaal(con: sqlite3.Connection, vak_naam: str, week: int, deel: int = 1, max_tekens: int = 60000) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    alinea = _week_tekst(con, vak, week)
    delen: list[list[str]] = [[]]
    lengte = 0
    for a in alinea:
        if lengte + len(a) > max_tekens and delen[-1]:
            delen.append([])
            lengte = 0
        delen[-1].append(a)
        lengte += len(a) + 1
    deel = max(1, min(deel, len(delen)))
    kop = f"(Deel {deel} van {len(delen)}" + (", vraag het volgende deel op met deel=" + str(deel + 1) if deel < len(delen) else "") + ")"
    return kop + "\n\n" + "\n\n".join(delen[deel - 1])


# ---------------------------------------------------------------- zoeken en bronnen

def _fts_query(zoekterm: str, operator: str) -> str:
    woorden = [w for w in re.findall(r"[\w:.-]+", zoekterm) if len(w) > 1]
    # prefix-zoeken: "legaliteit" vindt ook "legaliteitsbeginsel"
    return f" {operator} ".join(f'"{w}"*' if len(w) >= 4 and re.fullmatch(r"\w+", w) else f'"{w}"' for w in woorden)


def zoek(con: sqlite3.Connection, vak_naam: str, zoekterm: str, max_resultaten: int = 15) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    rijen = []
    for op in ("AND", "OR"):
        q = _fts_query(zoekterm, op)
        if not q:
            return "Lege zoekterm."
        rijen = con.execute(
            """SELECT soort, ref_id, snippet(zoekindex, 0, '**', '**', '…', 24) AS fragment
               FROM zoekindex WHERE zoekindex MATCH ? AND vak_id = ? ORDER BY bm25(zoekindex) LIMIT ?""",
            (q, vak["id"], max_resultaten)).fetchall()
        if rijen:
            break
    if not rijen:
        return f"Niets gevonden voor '{zoekterm}' in {vak['naam']}."
    regels = [f"Zoekresultaten voor '{zoekterm}' in {vak['naam']}:", ""]
    for r in rijen:
        if r["soort"] == "segment":
            x = con.execute("""SELECT b.code, g.start FROM segmenten g JOIN bronnen b ON b.id = g.bron_id
                               WHERE g.id = ?""", (r["ref_id"],)).fetchone()
            ref = f"[{x['code']} {db.fmt_tijd(x['start'])}]" if x else "[?]"
        elif r["soort"] == "toets":
            x = con.execute("""SELECT t.code, p.nr FROM toets_paginas p JOIN toetsen t ON t.id = p.toets_id
                               WHERE p.id = ?""", (r["ref_id"],)).fetchone()
            ref = f"[{x['code']} p{x['nr']}] (oefentoets)" if x else "[?]"
        else:
            x = con.execute("""SELECT b.code, s.nr FROM slides s JOIN bronnen b ON b.id = s.bron_id
                               WHERE s.id = ?""", (r["ref_id"],)).fetchone()
            ref = f"[{x['code']} p{x['nr']}]" if x else "[?]"
        regels.append(f"- {ref} {r['fragment']}")
    return "\n".join(regels)


def toon_bron(con: sqlite3.Connection, vak_naam: str, verwijzing: str, context_seconden: int = 60) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    code, tijd, slide_nr = db.parse_verwijzing(verwijzing)
    if code.startswith("T"):
        return lees_toets(con, vak["naam"], code, pagina=slide_nr)
    bron = con.execute("SELECT * FROM bronnen WHERE vak_id = ? AND code = ?", (vak["id"], code)).fetchone()
    if not bron:
        return f"Bron {code} bestaat niet in {vak['naam']}."
    kop = f"**{code}** = {bron['titel']} (week {bron['week']})\nBestand: {bron['pad']}"
    if bron["soort"] == "audio":
        if tijd is None:
            return kop + "\nGeef een tijdstip mee, bijv. '" + code + " 12:30'."
        rijen = con.execute(
            """SELECT g.start, g.tekst, k.slide_id FROM segmenten g LEFT JOIN koppelingen k ON k.segment_id = g.id
               WHERE g.bron_id = ? AND g.eind >= ? AND g.start <= ? ORDER BY g.start""",
            (bron["id"], tijd - context_seconden, tijd + context_seconden)).fetchall()
        if not rijen:
            return kop + f"\nGeen tekst rond {db.fmt_tijd(tijd)} (duur {db.fmt_tijd(bron['duur'] or 0)})."
        regels = [kop, f"Transcript rond {db.fmt_tijd(tijd)}:"]
        for r in rijen:
            pijl = "→ " if r["start"] <= tijd < r["start"] + 15 else "  "
            regels.append(f"{pijl}[{db.fmt_tijd(r['start'])}] {r['tekst']}")
        slide_ids = {r["slide_id"] for r in rijen if r["slide_id"]}
        for sid in slide_ids:
            s = con.execute("SELECT s.nr, b.code FROM slides s JOIN bronnen b ON b.id = s.bron_id WHERE s.id = ?",
                            (sid,)).fetchone()
            regels.append(f"Hoort bij slide [{s['code']} p{s['nr']}]")
        return "\n".join(regels)
    # slides
    if slide_nr is None:
        aantal = con.execute("SELECT COUNT(*) FROM slides WHERE bron_id = ?", (bron["id"],)).fetchone()[0]
        return kop + f"\n{aantal} slides. Geef een slidenummer mee, bijv. '{code} p3'."
    s = con.execute("SELECT * FROM slides WHERE bron_id = ? AND nr = ?", (bron["id"], slide_nr)).fetchone()
    if not s:
        return kop + f"\nSlide {slide_nr} bestaat niet."
    regels = [kop, f"Slide {slide_nr}:", s["tekst"] or "(geen tekst)"]
    if s["notities"]:
        regels.append(f"Notities: {s['notities']}")
    momenten = con.execute(
        """SELECT b.code, MIN(g.start) van, MAX(g.eind) tot FROM koppelingen k
           JOIN segmenten g ON g.id = k.segment_id JOIN bronnen b ON b.id = g.bron_id
           WHERE k.slide_id = ? GROUP BY b.code""", (s["id"],)).fetchall()
    for m in momenten:
        regels.append(f"Besproken in [{m['code']} {db.fmt_tijd(m['van'])}] tot {db.fmt_tijd(m['tot'])}")
    return "\n".join(regels)


# ---------------------------------------------------------------- samenvattingen

HAAK_RE = re.compile(r"\[([^\[\]]*(?:W\d+-[AS]\d+|\bT\d+\b)[^\[\]]*)\]", re.IGNORECASE)


EIGEN_SECTIE_RE = re.compile(r"^#{1,3}\s*(oefenvragen|antwoorden|voorbeeldcasus)", re.I)


def _zonder_eigen_delen(tekst: str) -> str:
    """Laat de delen weg waar geen bronverwijzing verwacht wordt: oefenvragen, antwoorden,
    de zelfbedachte voorbeeldcasus en '> **Aanvulling:**'-blokken (ook als ze meerdere regels beslaan)."""
    uit, overslaan, in_aanvulling = [], False, False
    for regel in tekst.splitlines():
        s = regel.strip()
        if s.startswith("#"):
            overslaan = bool(EIGEN_SECTIE_RE.match(s))
            in_aanvulling = False
        if s.startswith(">"):
            if "**Aanvulling" in s:
                in_aanvulling = True
            if in_aanvulling:
                continue
        else:
            in_aanvulling = False
        if not overslaan:
            uit.append(regel)
    return "\n".join(uit)


def controleer_verwijzingen(con: sqlite3.Connection, vak_id: int, tekst: str) -> tuple[int, list[str], int]:
    """Geeft (aantal geldige verwijzingen, problemen, aantal inhoudelijke alinea's zonder verwijzing)."""
    bronnen = {r["code"]: r for r in con.execute("SELECT * FROM bronnen WHERE vak_id = ?", (vak_id,))}
    toetsen = {r["code"]: r for r in con.execute("SELECT * FROM toetsen WHERE vak_id = ?", (vak_id,))}
    goed, problemen = 0, []
    for haak in HAAK_RE.findall(tekst):
        for stuk in re.split(r"[;,]", haak):
            stuk = stuk.strip()
            if not stuk:
                continue
            try:
                code, tijd, nr = db.parse_verwijzing(stuk)
            except ValueError:
                problemen.append(f"onleesbaar: [{stuk}]")
                continue
            if code.startswith("T"):
                t = toetsen.get(code)
                if not t:
                    problemen.append(f"bestaat niet: [{stuk}]")
                elif nr is not None and not con.execute(
                        "SELECT 1 FROM toets_paginas WHERE toets_id = ? AND nr = ?", (t["id"], nr)).fetchone():
                    problemen.append(f"pagina bestaat niet: [{stuk}]")
                else:
                    goed += 1
                continue
            b = bronnen.get(code)
            if not b:
                problemen.append(f"bestaat niet: [{stuk}]")
            elif tijd is not None and b["duur"] and tijd > b["duur"] + 5:
                problemen.append(f"tijd na einde opname ({db.fmt_tijd(b['duur'])}): [{stuk}]")
            elif nr is not None and not con.execute(
                    "SELECT 1 FROM slides WHERE bron_id = ? AND nr = ?", (b["id"], nr)).fetchone():
                problemen.append(f"slide bestaat niet: [{stuk}]")
            else:
                goed += 1
    for blok in re.split(r"\n\s*\n", tekst):
        m = re.search(r"\b(?:antwoord|optie|juiste antwoord is)\s*:?\s*\(?\*?\*?([A-D])\b(?![\w'])", blok, re.I)
        if m:
            # in de buurt (dit blok of de 1200 tekens ervoor) moeten de opties staan, bv. 'A.' 'B)' 'C:' aan het begin van een regel
            voor = tekst[max(0, tekst.find(blok) - 1200): tekst.find(blok) + len(blok)]
            opties = len(set(re.findall(r"(?m)^\s*(?:[-*]\s*)?\**\(?([A-D])[.):]", voor)))
            if opties < 3:
                fragment = re.sub(r"\s+", " ", blok[max(0, m.start() - 60): m.end() + 20]).strip()
                problemen.append(f"antwoord zonder de vraag erbij: '…{fragment}…'. Citeer de volledige vraag met alle opties.")
    zonder = 0
    for blok in re.split(r"\n\s*\n|\n(?=\s*[-*•]|\s*\d+\.)", _zonder_eigen_delen(tekst)):
        b = blok.strip()
        if len(b) > 60 and not b.startswith("#") and not HAAK_RE.search(b) and "**Aanvulling" not in b:
            zonder += 1
    return goed, problemen, zonder


def _bestandsnaam(t: str) -> str:
    t = re.sub(r"[^\w .-]", "", t).strip().strip(". ")      # geen '.', '..' of een punt aan het eind (Windows)
    return t or "onbenoemd"


def sla_samenvatting_op(con: sqlite3.Connection, cfg: Config, vak_naam: str, niveau: str, sleutel: str, inhoud: str) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    niveau = niveau.lower().strip()
    if niveau not in ("week", "onderwerp", "totaal"):
        raise ValueError("niveau moet 'week', 'onderwerp' of 'totaal' zijn")
    sleutel = "totaal" if niveau == "totaal" else str(sleutel).strip()
    if niveau == "week":
        sleutel = str(int(re.sub(r"\D", "", sleutel) or 0))
    goed, problemen, zonder = controleer_verwijzingen(con, vak["id"], inhoud)
    versie = (con.execute("SELECT MAX(versie) FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=?",
                          (vak["id"], niveau, sleutel)).fetchone()[0] or 0) + 1
    con.execute("INSERT INTO samenvattingen (vak_id, niveau, sleutel, versie, inhoud, aangemaakt) VALUES (?,?,?,?,?,?)",
                (vak["id"], niveau, sleutel, versie, inhoud, db.nu()))
    con.commit()
    pad = exporteer_samenvatting(con, cfg, vak, niveau, sleutel)
    rapport = [f"Opgeslagen als {niveau} {sleutel} versie {versie} ({pad.name}).",
               f"Geldige bronverwijzingen: {goed}."]
    if problemen:
        rapport.append("PROBLEMEN met verwijzingen (corrigeer en sla opnieuw op): " + "; ".join(problemen[:20]))
    if zonder:
        rapport.append(f"{zonder} inhoudelijke alinea('s) zonder bronverwijzing. Voeg verwijzingen toe waar het om stof uit de colleges gaat.")
    if goed == 0:
        rapport.append("WAARSCHUWING: geen enkele geldige bronverwijzing. De samenvatting is zo niet controleerbaar.")
    return "\n".join(rapport)


def exporteer_samenvatting(con: sqlite3.Connection, cfg: Config, vak: sqlite3.Row, niveau: str, sleutel: str) -> Path:
    r = con.execute("""SELECT * FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=?
                       ORDER BY versie DESC LIMIT 1""", (vak["id"], niveau, sleutel)).fetchone()
    if niveau == "week":
        naam = f"Week {int(sleutel):02d}"
    elif niveau == "onderwerp":
        naam = f"Onderwerp - {sleutel}"
    else:
        naam = "Totaal"
    from .veilig import onder
    map_ = onder(cfg.samenvattingen, _bestandsnaam(vak["naam"]))
    map_.mkdir(parents=True, exist_ok=True)
    pad = map_ / f"{_bestandsnaam(naam)}.md"
    gebruikt = {m.upper() for m in re.findall(r"W\d+-[AS]\d+|\bT\d+\b", r["inhoud"], re.IGNORECASE)}
    legenda = [f"- {b['code']}: {b['titel']} — {b['pad']}" for b in con.execute(
        "SELECT * FROM bronnen WHERE vak_id = ? ORDER BY week, code", (vak["id"],)) if b["code"] in gebruikt]
    legenda += [f"- {t['code']} (oefentoets): {t['titel']} — {t['pad']}" for t in con.execute(
        "SELECT * FROM toetsen WHERE vak_id = ? ORDER BY id", (vak["id"],)) if t["code"] in gebruikt]
    tekst = (f"<!-- {vak['naam']} | {niveau} {sleutel} | versie {r['versie']} | {r['aangemaakt']} -->\n\n"
             + r["inhoud"].rstrip()
             + ("\n\n---\n**Bronnen** (tijd = minuut:seconde in de opname, p = slidenummer)\n" + "\n".join(legenda) if legenda else "")
             + "\n")
    pad.write_text(tekst, encoding="utf-8")
    return pad


def lees_samenvatting(con: sqlite3.Connection, vak_naam: str, niveau: str | None = None, sleutel: str | None = None) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    if not niveau:
        rijen = con.execute("""SELECT niveau, sleutel, MAX(versie) v, MAX(aangemaakt) t FROM samenvattingen
                               WHERE vak_id = ? GROUP BY niveau, sleutel ORDER BY niveau, sleutel""", (vak["id"],)).fetchall()
        if not rijen:
            return f"Nog geen samenvattingen voor {vak['naam']}."
        return "Beschikbaar:\n" + "\n".join(f"- {r['niveau']} {r['sleutel']} (v{r['v']}, {r['t']})" for r in rijen)
    if niveau == "totaal":
        sleutel = "totaal"
    elif niveau == "week" and sleutel is not None:
        sleutel = str(int(re.sub(r"\D", "", str(sleutel)) or 0))
    r = con.execute("""SELECT * FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=?
                       ORDER BY versie DESC LIMIT 1""", (vak["id"], niveau, str(sleutel))).fetchone()
    if not r:
        return f"Geen samenvatting {niveau} {sleutel} voor {vak['naam']}."
    return f"*{niveau} {r['sleutel']} · versie {r['versie']} · {r['aangemaakt'].replace('T', ' ')[:16]}*\n\n{r['inhoud']}"


# ---------------------------------------------------------------- oefentoetsen

def lijst_toetsen(con: sqlite3.Connection, vak_naam: str) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    rijen = con.execute(
        """SELECT t.*, COUNT(p.id) n, SUM(LENGTH(p.tekst)) tekens FROM toetsen t
           LEFT JOIN toets_paginas p ON p.toets_id = t.id WHERE t.vak_id = ? GROUP BY t.id ORDER BY t.id""",
        (vak["id"],)).fetchall()
    if not rijen:
        return (f"Geen oefentoetsen voor {vak['naam']}. Zet ze in de inbox in de map "
                f"'{vak['naam']}\\Oefentoetsen' of kies 'Oefentoets' in de app.")
    regels = [f"Oefentoetsen {vak['naam']}:", ""]
    for r in rijen:
        let_op = " — GEEN LEESBARE TEKST (scan)" if not r["tekens"] else ""
        regels.append(f"- {r['code']}: {r['titel']} ({r['n']} pagina's){let_op}")
    return "\n".join(regels)


def lees_toets(con: sqlite3.Connection, vak_naam: str, code: str, pagina: int | None = None) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    t = con.execute("SELECT * FROM toetsen WHERE vak_id = ? AND code = ?", (vak["id"], code.upper().strip())).fetchone()
    if not t:
        return f"Oefentoets {code} bestaat niet in {vak['naam']}."
    q = "SELECT * FROM toets_paginas WHERE toets_id = ?" + (" AND nr = ?" if pagina else "") + " ORDER BY nr"
    paginas = con.execute(q, (t["id"], pagina) if pagina else (t["id"],)).fetchall()
    regels = [f"**{t['code']}** = {t['titel']} (oefentoets)", f"Bestand: {t['pad']}", ""]
    for p in paginas:
        regels.append(f"[{t['code']} p{p['nr']}]\n{p['tekst'] or '(geen leesbare tekst op deze pagina)'}\n")
    return "\n".join(regels)


# ---------------------------------------------------------------- onderwerpen en jargon

def stel_onderwerpen_in(con: sqlite3.Connection, vak_naam: str, onderwerpen: list[dict]) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    for o in onderwerpen:
        weken = o.get("weken", "")
        if isinstance(weken, list):
            weken = ",".join(str(w) for w in weken)
        con.execute("""INSERT INTO onderwerpen (vak_id, naam, beschrijving, weken) VALUES (?,?,?,?)
                       ON CONFLICT(vak_id, naam) DO UPDATE SET beschrijving = excluded.beschrijving, weken = excluded.weken""",
                    (vak["id"], o["naam"].strip(), o.get("beschrijving", ""), str(weken)))
    con.commit()
    rijen = con.execute("SELECT * FROM onderwerpen WHERE vak_id = ? ORDER BY id", (vak["id"],)).fetchall()
    return "Onderwerpen:\n" + "\n".join(f"- {r['naam']} (weken {r['weken'] or '?'}): {r['beschrijving']}" for r in rijen)


def voeg_jargon_toe(con: sqlite3.Connection, vak_naam: str, termen: list[str]) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    huidig = [t.strip() for t in vak["jargon"].split(",") if t.strip()]
    for t in termen:
        if t.strip() and t.strip().lower() not in {h.lower() for h in huidig}:
            huidig.append(t.strip())
    con.execute("UPDATE vakken SET jargon = ? WHERE id = ?", (", ".join(huidig), vak["id"]))
    con.commit()
    return (f"Jargon voor {vak['naam']} ({len(huidig)} termen) bijgewerkt. Geldt voor nieuwe transcripties; "
            f"opnieuw transcriberen kan met: studiehulp opnieuw {vak['naam']} <code>.")


# ---------------------------------------------------------------- oefenvragen (Leitner-herhaling)

INTERVAL_DAGEN = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16}


def sla_vragen_op(con: sqlite3.Connection, vak_naam: str, vragen: list[dict]) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    from . import oefenen
    oefenen.zorg_voor_schema(con)
    vandaag = date.today().isoformat()
    ids = []
    for v in vragen:
        if not v.get("vraag") or not v.get("antwoord"):
            raise ValueError("Elke vraag heeft minstens 'vraag' en 'antwoord' nodig.")
        opties = v.get("opties", "")
        if isinstance(opties, list):
            opties = json.dumps(opties, ensure_ascii=False)
        week = v.get("week")
        begeleiding = {k: v[k] for k in ("niveau", "stappen", "voorbeeld", "uitleg_per_optie", "kern") if v.get(k)}
        if begeleiding.get("niveau") is not None:
            try:
                begeleiding["niveau"] = max(1, min(3, int(begeleiding["niveau"])))
            except (TypeError, ValueError):
                begeleiding.pop("niveau")
        cur = con.execute(
            """INSERT INTO vragen (vak_id, week, onderwerp, soort, vraag, opties, antwoord, toelichting, bronnen,
               volgende_keer, aangemaakt, begeleiding) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (vak["id"], int(week) if week not in (None, "") else None, v.get("onderwerp"), v.get("soort", "open"),
             v["vraag"], opties, v["antwoord"], v.get("toelichting", ""), v.get("bronnen", ""), vandaag, db.nu(),
             json.dumps(begeleiding, ensure_ascii=False) if begeleiding else None))
        ids.append(cur.lastrowid)
    con.commit()
    return f"{len(ids)} vragen opgeslagen (id {ids[0]}–{ids[-1]})." if ids else "Geen vragen ontvangen."


def sla_leerlijn_op(con: sqlite3.Connection, vak_naam: str, onderwerpen: list[dict]) -> str:
    from . import oefenen
    vak = db.vak_of_fout(con, vak_naam)
    n = oefenen.sla_leerlijn_op(con, vak["id"], onderwerpen)
    return f"Leerlijn van {vak['naam']} opgeslagen: {n} onderwerpen."


def oefenvragen(con: sqlite3.Connection, vak_naam: str, aantal: int = 5, week: int | None = None,
                onderwerp: str | None = None) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    filters, params = ["vak_id = ?"], [vak["id"]]
    if week is not None:
        filters.append("week = ?")
        params.append(week)
    if onderwerp:
        filters.append("onderwerp LIKE ?")
        params.append(f"%{onderwerp}%")
    waar = " AND ".join(filters)
    vandaag = date.today().isoformat()
    rijen = con.execute(
        f"""SELECT * FROM vragen WHERE {waar}
            ORDER BY (volgende_keer IS NULL OR volgende_keer <= ?) DESC, doos ASC, volgende_keer ASC, RANDOM()
            LIMIT ?""", (*params, vandaag, aantal)).fetchall()
    if not rijen:
        return "Geen oefenvragen gevonden met deze filters. Maak er eerst een aantal aan (sla_vragen_op)."
    regels = ["Oefenvragen (TOON HET MODELANTWOORD PAS NA HET ANTWOORD VAN DE STUDENT):"]
    for r in rijen:
        opties = ""
        if r["opties"]:
            try:
                opties = "\n   Opties: " + " | ".join(json.loads(r["opties"]))
            except ValueError:
                opties = "\n   Opties: " + r["opties"]
        regels.append(
            f"\n- id {r['id']} | {r['soort']} | week {r['week'] or '?'} | {r['onderwerp'] or '-'} | doos {r['doos']}/5"
            f"\n   Vraag: {r['vraag']}{opties}"
            f"\n   Modelantwoord: {r['antwoord']}"
            + (f"\n   Toelichting: {r['toelichting']}" if r["toelichting"] else "")
            + (f"\n   Bronnen: {r['bronnen']}" if r["bronnen"] else ""))
    return "\n".join(regels)


def registreer_antwoord(con: sqlite3.Connection, vraag_id: int, score: float) -> str:
    v = con.execute("SELECT * FROM vragen WHERE id = ?", (vraag_id,)).fetchone()
    if not v:
        raise ValueError(f"Vraag {vraag_id} bestaat niet.")
    score = max(0.0, min(1.0, float(score)))
    doos = v["doos"]
    if score >= 0.8:
        doos = min(5, doos + 1)
    elif score < 0.5:
        doos = 1
    volgende = (date.today() + timedelta(days=INTERVAL_DAGEN[doos])).isoformat()
    con.execute("UPDATE vragen SET doos = ?, volgende_keer = ? WHERE id = ?", (doos, volgende, vraag_id))
    con.execute("INSERT INTO resultaten (vraag_id, score, tijd) VALUES (?,?,?)", (vraag_id, score, db.nu()))
    try:   # overhoren met Claude telt ook mee voor XP, reeks en dagdoel in de oefenpagina
        from . import oefenen
        oefenen.zorg_voor_schema(con)
        con.execute("INSERT INTO oefen_log (tijd, dag, vraag_id, modus, score, xp) VALUES (?,?,?,?,?,?)",
                    (db.nu(), date.today().isoformat(), vraag_id, "claude", score, oefenen._xp_voor(score, 0, "claude")))
    except Exception:
        pass
    con.commit()
    return f"Vraag {vraag_id}: score {score:.0%}, nu in doos {doos}/5, volgende herhaling {volgende}."


def voortgang(con: sqlite3.Connection, vak_naam: str) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    vandaag = date.today().isoformat()
    rijen = con.execute(
        """SELECT COALESCE(onderwerp, 'week ' || COALESCE(week, '?')) AS groep, COUNT(*) n, AVG(doos) d,
                  SUM(volgende_keer <= ?) open_,
                  (SELECT AVG(r.score) FROM resultaten r JOIN vragen v2 ON v2.id = r.vraag_id
                   WHERE v2.vak_id = vragen.vak_id
                     AND COALESCE(v2.onderwerp, 'week ' || COALESCE(v2.week, '?')) = COALESCE(vragen.onderwerp, 'week ' || COALESCE(vragen.week, '?'))) s
           FROM vragen WHERE vak_id = ? GROUP BY groep ORDER BY AVG(doos)""", (vandaag, vak["id"])).fetchall()
    if not rijen:
        return f"Nog geen oefenvragen voor {vak['naam']}."
    regels = [f"Voortgang {vak['naam']} (doos 1 = nog zwak, 5 = beheerst):", ""]
    for r in rijen:
        score = f"{r['s']:.0%}" if r["s"] is not None else "nog niet geoefend"
        regels.append(f"- {r['groep']}: {r['n']} vragen, gem. doos {r['d']:.1f}, gem. score {score}, {r['open_']} nu aan de beurt")
    return "\n".join(regels)


# ---------------------------------------------------------------- markeringen uit de lezer

KLEUR_BETEKENIS = {
    "geel": "Belangrijk",
    "groen": "Definitie / kernbegrip",
    "blauw": "Bron / verwijzing",   # pakketten kunnen de namen aanpassen (Rechten: Wetsartikel / arrest)
    "roze": "Snap ik niet",
    "notitie": "Notitie",
}


def markeringen(con: sqlite3.Connection, vak_naam: str, soort: str | None = None) -> str:
    """Markeringen en opmerkingen die de student in de lezer heeft gemaakt."""
    vak = db.vak_of_fout(con, vak_naam)
    namen = dict(KLEUR_BETEKENIS)
    try:
        from . import plugins
        from .config import laad_config
        namen.update(plugins.markering_namen(con, laad_config().basis))
    except Exception:  # noqa: BLE001
        pass
    filters, params = ["vak_id = ?"], [vak["id"]]
    if soort:
        sleutel = next((k for k, v in namen.items() if soort.lower() in (k, v.lower()) or v.lower().startswith(soort.lower())), soort.lower())
        filters.append("kleur = ?")
        params.append(sleutel)
    rijen = con.execute(f"SELECT * FROM annotaties WHERE {' AND '.join(filters)} ORDER BY niveau, sleutel, positie",
                        params).fetchall()
    if not rijen:
        return f"Geen markeringen{' van soort ' + soort if soort else ''} in {vak['naam']}."
    regels = [f"Markeringen van de student in {vak['naam']} ({len(rijen)}):", ""]
    huidig = None
    for r in rijen:
        groep = f"{r['niveau']} {r['sleutel']}"
        if groep != huidig:
            regels.append(f"### Samenvatting {groep}")
            huidig = groep
        notitie = f"\n  Opmerking student: {r['opmerking']}" if r["opmerking"] else ""
        regels.append(f"- [{namen.get(r['kleur'], r['kleur'])}] \"{r['citaat']}\"{notitie}")
    return "\n".join(regels)


# ---------------------------------------------------------------- schrijfstijl

STANDAARD_STIJL = {
    "vorm": 6,              # 0 = vooral opsommingen ... 10 = volledig doorlopende tekst
    "lengte": "normaal",    # kort | normaal | uitgebreid
    "aanvullen": "beperkt", # uit | beperkt | ruim
    "toon": "toegankelijk", # toegankelijk | academisch
    "kern_bovenaan": True, "voorbeelden": True, "schemas": True, "tentamentips": True, "valkuilen": False,
    "oefenvragen": True, "veel_voorbeelden": False,
    "eigen": "",
}

_VORM = [
    (2, "Schrijf vooral in opsommingen met korte, volledige zinnen. Gebruik alleen een korte inleidende zin per onderdeel."),
    (4, "Gebruik opsommingen als basis, maar begin elk onderdeel met een korte alinea (2-3 zinnen) die uitlegt waar het om gaat en hoe het samenhangt met het vorige."),
    (6, "Zoek een evenwicht: leg de stof uit in samenhangende alinea's die het 'waarom' en de samenhang tussen leerstukken duidelijk maken. Gebruik opsommingen alleen voor vereisten, stappen en echte lijstjes."),
    (8, "Schrijf vooral doorlopende, samenhangende tekst in goedlopende alinea's, zoals een goed studieboek. Leg verbanden expliciet ('dit is van belang omdat…', 'anders dan bij…'). Opsommingen alleen waar ze echt helpen, zoals bij vereisten of een toetsingsschema."),
    (10, "Schrijf volledig in doorlopend proza, als een helder geschreven hoofdstuk van een studieboek met een duidelijke rode draad. Geen opsommingen, behalve een toetsingsschema waar dat onmisbaar is."),
]
_LENGTE = {
    "kort": "Houd het compact: ongeveer 500-900 woorden per lesweek. Alleen de kern en wat tentamenstof is.",
    "normaal": "Ongeveer 1200-1800 woorden per lesweek: volledig, maar zonder herhaling.",
    "uitgebreid": "Uitgebreid: ongeveer 2500-3500 woorden per lesweek. Werk alle leerstukken grondig uit, met nuances, uitzonderingen en wat de docent erover zei.",
}
_AANVULLEN = {
    "uit": "Vul NIETS aan uit eigen kennis: alleen wat in de colleges, slides en syllabus staat.",
    "beperkt": ("Je mag kort aanvullen uit eigen kennis waar de colleges summier zijn of een begrip niet uitleggen, maar alleen als je zeker "
                "bent van de juistheid."),
    "ruim": ("Vul gerust aan uit eigen kennis: achtergrond, extra uitleg, verbanden met andere leerstukken en bekende voorbeelden, "
             "zolang je zeker bent van de juistheid."),
}
AANVULLING_REGEL = ("Elke aanvulling die NIET uit het materiaal komt, zet je in een apart blok dat begint met '> **Aanvulling:** ' "
                    "(markdown-citaat). Zo ziet de student wat uit het college komt en wat niet. Noem in een aanvulling geen bron, "
                    "naam of nummer waarvan je niet zeker bent dat die bestaat en klopt; liever geen bron dan een verzonnen bron. "
                    "Aanvullingen krijgen geen bronverwijzing.")


def lees_stijl(con: sqlite3.Connection, vak_naam: str | None) -> tuple[dict, str]:
    """Geeft (instellingen, herkomst). Volgorde: vak-specifiek -> standaard -> ingebouwd."""
    import json as _json
    vak_id = None
    if vak_naam:
        v = db.vind_vak(con, vak_naam)
        vak_id = v["id"] if v else None
    for vid, herkomst in ((vak_id, "vak"), (0, "standaard")):
        if vid is None:
            continue
        r = con.execute("SELECT instellingen FROM schrijfstijl WHERE vak_id = ?", (vid,)).fetchone()
        if r:
            return {**STANDAARD_STIJL, **_json.loads(r["instellingen"])}, herkomst
    return dict(STANDAARD_STIJL), "ingebouwd"


def bewaar_stijl(con: sqlite3.Connection, vak_naam: str | None, instellingen: dict | None) -> None:
    import json as _json
    vak_id = db.vak_of_fout(con, vak_naam)["id"] if vak_naam else 0
    if instellingen is None:  # vak-specifiek profiel weghalen -> valt terug op standaard
        con.execute("DELETE FROM schrijfstijl WHERE vak_id = ?", (vak_id,))
    else:
        schoon = {k: instellingen[k] for k in STANDAARD_STIJL if k in instellingen}
        schoon["vorm"] = max(0, min(10, int(schoon.get("vorm", 6))))
        con.execute("INSERT OR REPLACE INTO schrijfstijl (vak_id, instellingen, gewijzigd) VALUES (?,?,?)",
                    (vak_id, _json.dumps(schoon, ensure_ascii=False), db.nu()))
    con.commit()


VRAAG_REGEL = ("VRAGEN ALTIJD VOLLEDIG: noem je een oefenvraag, tentamenvraag of vraag uit een oefentoets, citeer dan eerst de "
               "volledige vraag (bij meerkeuze met alle antwoordopties) en geef pas daarna het antwoord met uitleg. Nooit alleen "
               "'antwoord D' of een letter zonder de vraag erbij; de lezer heeft de vraag niet voor zich.")


def stijl_instructies(stijl: dict) -> str:
    vorm = next(t for grens, t in _VORM if stijl["vorm"] <= grens)
    delen = [f"VORM: {vorm}", f"LENGTE: {_LENGTE.get(stijl['lengte'], _LENGTE['normaal'])}",
             f"AANVULLEN: {_AANVULLEN.get(stijl['aanvullen'], _AANVULLEN['beperkt'])}"]
    if stijl["aanvullen"] != "uit":
        delen.append(f"MARKERING AANVULLINGEN: {AANVULLING_REGEL}")
    delen.append("TOON: " + ("Helder en toegankelijk, maar juridisch precies: gebruik de juiste termen en leg nieuwe termen kort uit."
                             if stijl["toon"] == "toegankelijk" else
                             "Academisch en formeel, zoals een juridisch handboek; precieze terminologie."))
    onderdelen = []
    if stijl["kern_bovenaan"]:
        onderdelen.append("begin met 'In het kort': de kern van de week in 3-5 zinnen")
    if stijl["voorbeelden"]:
        onderdelen.append("concrete voorbeelden (bij voorkeur die van de docent) om lastige punten te verduidelijken")
    if stijl["schemas"]:
        onderdelen.append("toetsingsschema's per leerstuk (vereisten in de volgorde waarin je ze op het tentamen toetst)")
    if stijl["tentamentips"]:
        onderdelen.append("een blok 'Tentamentip' waar de docent iets als tentamenstof benadrukte")
    if stijl["valkuilen"]:
        onderdelen.append("een korte paragraaf 'Veelgemaakte fouten'")
    if stijl.get("oefenvragen"):
        onderdelen.append("sluit elke week af (bij een totaal- of onderwerpsamenvatting: elk hoofdstuk) met '### Oefenvragen': "
                          "4-6 vragen in tentamenstijl, een mix van meerkeuzevragen (met alle antwoordopties A t/m D uitgeschreven) "
                          "en open vragen of korte casussen, waar mogelijk gebaseerd op de oefenvragen en oefentoetsen van het vak; "
                          "direct daarna '### Antwoorden' met per vraag het juiste antwoord, een korte uitleg waarom, en bij "
                          "meerkeuze waarom de andere opties niet kloppen")
    if stijl["voorbeelden"] and stijl.get("veel_voorbeelden"):
        onderdelen.append("veel voorbeelden: geef bij elk leerstuk minstens één concreet, alledaags voorbeeld of mini-casus")
    if onderdelen:
        delen.append("ONDERDELEN: " + "; ".join(onderdelen) + ".")
    delen.append("ALTIJD: elke inhoudelijke bewering uit het materiaal krijgt een bronverwijzing zoals [W3-A1 12:30] of [W3-S1 p4]; "
                 "lopende tekst mag de verwijzing aan het eind van de zin of alinea hebben.")
    delen.append(VRAAG_REGEL)
    if stijl.get("eigen", "").strip():
        delen.append(f"EIGEN WENS VAN DE STUDENT (gaat voor): {stijl['eigen'].strip()}")
    return "\n".join(f"- {d}" for d in delen)


def schrijfstijl(con: sqlite3.Connection, vak_naam: str) -> str:
    stijl, herkomst = lees_stijl(con, vak_naam)
    kop = {"vak": f"Schrijfstijl voor {vak_naam} (speciaal voor dit vak ingesteld)",
           "standaard": "Schrijfstijl (standaard voor alle vakken)", "ingebouwd": "Schrijfstijl (standaardinstelling)"}[herkomst]
    return f"{kop}. Volg dit nauwkeurig bij elke samenvatting:\n{stijl_instructies(stijl)}"


# ---------------------------------------------------------------- jurisprudentie

ECLI_RE = re.compile(r"\bECLI:[A-Z]{2}:[A-Z0-9]{1,8}:\d{4}:[A-Z0-9.]*[A-Z0-9]", re.I)
_MAAND = r"(?:jan(?:uari)?|feb(?:ruari)?|maart|mrt|apr(?:il)?|mei|jun(?:i)?|jul(?:i)?|aug(?:ustus)?|sep(?:t(?:ember)?)?|okt(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
_INSTANTIE = r"(?:HR|Hoge Raad|ABRvS|AbRS|Afdeling bestuursrechtspraak|Afdeling|CRvB|CBb|EHRM|HvJ(?: ?EU| ?EG)?|Hof van Justitie|Hof|Rb\.?|Rechtbank)"
DATUM_ARREST_RE = re.compile(rf"\b({_INSTANTIE})\s+(\d{{1,2}})\s+({_MAAND})\s+((?:18|19|20)\d\d)\b", re.I)
# "Haviltex-arrest", "het Kelderluikarrest", "arrest Lindenbaum/Cohen", "de zaak Benthem"
NAAM_ARREST_RE = re.compile(
    r"\b([A-Z][\w'’]+(?:[/ -](?:[A-Z][\w'’]+|\d+))?)[- ]?arrest\b"
    r"|\barrest\s+((?:[A-Z][\w'’]+)(?:\s?/\s?[A-Z][\w'’]+)?)")
_GEEN_NAAM = {"Het", "Dit", "Dat", "Een", "Deze", "Die", "Welk", "Welke", "Zo", "Ander", "Andere", "Eerste", "Tweede",
              "Hoge", "Raad", "Hetzelfde", "Volgende", "Vorige", "Bekende", "Beroemde", "Standaard", "In", "Op",
              "Van", "En", "Of", "Maar", "Ook", "Nog", "Dus", "Daar", "Hier", "Er", "We", "Wij", "Ik", "Je", "U",
              "Ze", "Zij", "Hij", "Wat", "Waar", "Hoe", "Als", "Wel", "Niet", "Geen", "Alle", "Elk", "Ieder", "Bij", "Uit",
              "Verplicht", "Verplichte", "Facultatief", "Facultatieve", "Belangrijk", "Belangrijke", "Recent", "Recente",
              "Actueel", "Actuele", "Nieuw", "Nieuwe", "Oud", "Oude", "Klassiek", "Klassieke", "Leidend", "Leidende",
              "Bekend", "Relevant", "Relevante", "Genoemde", "Besproken", "Zelfde", "Volgend"}
_BUNDEL_RE = re.compile(r"jurisprudentie|arresten|uitspraken|casebook|rechtspraak", re.I)


_DATUM_KORT = r"\d{1,2}\s?-\s?\d{1,2}\s?-\s?(?:18|19|20)\d\d"
# "HR 26 november 1957, ECLI:NL:HR:1957:18 (Vuurwerk)"  of tabelvorm "Lindenbaum/Cohen 31-01-1919 ECLI:..."
CITAAT_RE = re.compile(
    rf"(?:(?P<inst>{_INSTANTIE})\s+(?P<dag>\d{{1,2}})\s+(?P<maand>{_MAAND})\s+(?P<jaar>(?:18|19|20)\d\d)[,;]?\s*(?:[^()]{{0,40}}?))?"
    r"(?P<ecli>ECLI:[A-Z]{2}:[A-Z0-9]{1,8}:\d{4}:[A-Z0-9.]*[A-Z0-9])[.,;]?\s*(?:\((?P<naam>[^()]{2,70})\))?", re.I)
TABEL_RE = re.compile(rf"(?P<naam>[A-Z][\w'’.&]+(?:[ /-][\w'’.&]+){{0,4}}?)\s+(?P<datum>{_DATUM_KORT})\s+(?P<ecli>ECLI:[A-Z]{{2}}:[A-Z0-9]{{1,8}}:\d{{4}}:[A-Z0-9.]*[A-Z0-9])")
_ALGEMEEN = {"nederland", "staat", "gemeente", "minister", "college", "provincie", "amsterdam", "rotterdam", "den haag",
             "utrecht", "arnhem", "rechtbank", "belgie", "duitsland", "commissie", "raad", "inspecteur", "staatssecretaris",
             "burgemeester", "verzekeraar", "bank", "verkeer", "week", "arrest", "zaak", "uitspraak"}


def _plat(t: str) -> str:
    return re.sub(r"[^a-z]", "", t.lower())


def _afstand(a: str, b: str, maximum: int = 2) -> int:
    if abs(len(a) - len(b)) > maximum:
        return maximum + 1
    vorige = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        rij = [i]
        for j, cb in enumerate(b, 1):
            rij.append(min(vorige[j] + 1, rij[j - 1] + 1, vorige[j - 1] + (ca != cb)))
        if min(rij) > maximum:
            return maximum + 1
        vorige = rij
    return vorige[-1]


def _datum_naam(inst: str, dag: str, maand: str, jaar: str) -> str:
    return f"{inst} {int(dag)} {maand.rstrip('.').lower()} {jaar}"


def _catalogus(teksten: list[str]) -> tuple[dict[str, dict], dict[str, str]]:
    """Uit volledige vermeldingen (met ECLI) een catalogus en aliassen (naam/datum -> ECLI) halen."""
    cat: dict[str, dict] = {}
    alias: dict[str, str] = {}
    for t in teksten:
        for m in CITAAT_RE.finditer(t):
            e = m["ecli"].upper().rstrip(".")
            c = cat.setdefault(e, {"naam": "", "datum": ""})
            if m["naam"] and not c["naam"] and not ECLI_RE.search(m["naam"]) and m["naam"].strip()[:1].isupper():
                c["naam"] = re.sub(r"\s+", " ", m["naam"]).strip()
            if m["inst"] and not c["datum"]:
                c["datum"] = _datum_naam(m["inst"], m["dag"], m["maand"], m["jaar"])
        for m in TABEL_RE.finditer(t):
            e = m["ecli"].upper().rstrip(".")
            c = cat.setdefault(e, {"naam": "", "datum": ""})
            naam = re.sub(r"^\d+\s+", "", m["naam"]).strip()
            if not c["naam"] and naam.split()[0] not in _GEEN_NAAM:
                c["naam"] = naam
            if not c["datum"]:
                c["datum"] = re.sub(r"\s", "", m["datum"])
    for e, c in cat.items():
        if c["datum"]:
            alias[c["datum"].lower()] = e
        if c["naam"]:
            alias[c["naam"].lower()] = e
            for deel in re.split(r"\s*/\s*|\s+(?:t\.?a\.?v\.?|vs\.?|v\.)\s+", c["naam"]):
                d = deel.strip(" .").lower()
                if len(d) >= 5 and d not in _ALGEMEEN and not d.isdigit():
                    alias.setdefault(d, e)
    return cat, alias


def jurisprudentie_materiaal(con: sqlite3.Connection, vak_naam: str, deel: int = 1, max_tekens: int = 60000) -> str:
    """Alle vermelde uitspraken in colleges, slides, syllabus en toetsen (samengevoegd per uitspraak, met bronnen)
    + de volledige tekst van jurisprudentiebundels."""
    vak = db.vak_of_fout(con, vak_naam)
    # (tekst, ref, week, soort)   soort: college | slide | syllabus | toets
    teksten: list[tuple[str, str, int | None, str]] = []
    for r in con.execute("""SELECT g.tekst, g.start, b.code, b.week FROM segmenten g JOIN bronnen b ON b.id = g.bron_id
                            WHERE b.vak_id = ? ORDER BY b.code, g.start""", (vak["id"],)):
        teksten.append((r["tekst"], f"[{r['code']} {db.fmt_tijd(r['start'])}]", r["week"], "college"))
    bundels = []
    for b in con.execute("SELECT id, code, titel, pad, week FROM bronnen WHERE vak_id = ? AND soort = 'slides' AND status = 'klaar' ORDER BY code",
                         (vak["id"],)):
        naam_b = f"{b['titel']} {Path(b['pad'] or '').name}"
        is_bundel = bool(_BUNDEL_RE.search(naam_b))
        is_bundel = is_bundel and not naam_b.startswith("Canvas - ")
        soort = "bundel" if is_bundel else "canvas" if naam_b.startswith("Canvas - ") else "syllabus" if (b["week"] == 0 or re.search(r"syllabus|studiehandleiding", naam_b, re.I)) else "slide"
        if is_bundel:
            bundels.append(b)
        for s in con.execute("SELECT nr, tekst, notities FROM slides WHERE bron_id = ? ORDER BY nr", (b["id"],)):
            teksten.append((f"{s['tekst']} {s['notities']}", f"[{b['code']} p{s['nr']}]", b["week"], soort))
    for t in con.execute("SELECT id, code FROM toetsen WHERE vak_id = ?", (vak["id"],)):
        for p in con.execute("SELECT nr, tekst FROM toets_paginas WHERE toets_id = ? ORDER BY nr", (t["id"],)):
            teksten.append((p["tekst"], f"[{t['code']} p{p['nr']}]", None, "toets"))

    cat, alias = _catalogus([t for t, *_ in teksten])
    namen_re = None
    if alias:
        namen = sorted((a for a in alias if not re.search(r"\d{4}", a)), key=len, reverse=True)
        if namen:
            namen_re = re.compile(r"(?<![\w])(" + "|".join(re.escape(n).replace(r"\ ", r"[\s-]+") for n in namen) + r")(?![\w])", re.I)

    gevonden: dict[str, dict] = {}
    for tekst, ref, week, soort in teksten:
        in_deze: dict[str, int] = {}
        for m in ECLI_RE.finditer(tekst):
            in_deze.setdefault(m.group(0).upper().rstrip("."), m.start())
        for m in DATUM_ARREST_RE.finditer(tekst):
            d = _datum_naam(*m.groups())
            in_deze.setdefault(alias.get(d.lower(), d), m.start())
        if namen_re:
            for m in namen_re.finditer(tekst):
                gevonden_naam = re.sub(r"[\s-]+", " ", m.group(1).lower())
                in_deze.setdefault(alias.get(gevonden_naam, m.group(1)), m.start())
        for m in NAAM_ARREST_RE.finditer(tekst):
            naam = (m.group(1) or m.group(2) or "").strip(" -")
            eerste = re.split(r"[/ -]", naam)[0]
            if naam and eerste not in _GEEN_NAAM and len(_plat(naam)) >= 4:
                doel = alias.get(naam.lower()) or alias.get(eerste.lower())
                if not doel:   # verkeerd verstaan ("Boy Wisman" voor Booy/Wisman): vergelijk met bekende namen
                    p = _plat(naam)
                    doel = next((e for e, c in cat.items() if c["naam"] and len(p) >= 6
                                 and _afstand(p, _plat(c["naam"]), 2 if len(p) >= 9 else 1) <= (2 if len(p) >= 9 else 1)), None)
                in_deze.setdefault(doel or naam, m.start())
        for sleutel, pos in in_deze.items():
            g = gevonden.setdefault(sleutel.lower() if not sleutel.upper().startswith("ECLI") else sleutel,
                                    {"sleutel": sleutel, "refs": {}, "weken": set(), "context": "", "telling": {}})
            g["telling"][soort] = g["telling"].get(soort, 0) + 1
            g["refs"].setdefault(soort, [])
            if len(g["refs"][soort]) < 5 and ref not in g["refs"][soort]:
                g["refs"][soort].append(ref)
            if week and soort in ("college", "slide"):
                g["weken"].add(week)
            if soort in ("college", "slide") and not g["context"] or (soort == "college" and not g.get("ctx_college")):
                g["context"] = re.sub(r"\s+", " ", tekst[max(0, pos - 160): pos + 260]).strip()
                g["ctx_college"] = g.get("ctx_college") or soort == "college"

    def titel(g) -> str:
        s = g["sleutel"]
        c = cat.get(s.upper()) if s.upper().startswith("ECLI") else None
        if c:
            return " · ".join(x for x in (f"**{c['naam']}**" if c["naam"] else "", c["datum"], s.upper()) if x)
        if s.upper().startswith("ECLI"):
            return s.upper()
        return f"**{s}** (geen ECLI in het materiaal)"

    def gewicht(g):
        t = g["telling"]
        # syllabus en bundel tellen één keer: een bundel noemt de uitspraak vaak op elke pagina
        # op de studiebronnenlijst in Canvas = verplicht: dat weegt zwaar, maar telt één keer
        return (-(min(1, t.get("canvas", 0)) * 5 + t.get("college", 0) * 3 + t.get("slide", 0) * 2
                  + t.get("toets", 0) * 2 + min(1, t.get("syllabus", 0)) + min(1, t.get("bundel", 0))),
                titel(g).lower())

    labels = {"canvas": "verplicht (studiebronnen Canvas)", "college": "college", "slide": "slides",
              "syllabus": "syllabus", "bundel": "bundel", "toets": "toetsen"}
    regels = [f"# Jurisprudentie in {vak['naam']}", "",
              "## A. Uitspraken die genoemd worden, samengevoegd per uitspraak",
              "Gesorteerd op gewicht: op de verplichte lijst in Canvas telt het zwaarst, dan genoemd in college, dan slides "
              "en oefentoetsen, dan syllabus en bundel. "
              "Automatisch herkend, dus controleer: een losse naam zonder ECLI kan ook iets anders zijn.", ""]
    if not gevonden:
        regels.append("Geen vermeldingen gevonden.")
    for g in sorted(gevonden.values(), key=gewicht):
        telling = ", ".join(f"{labels[k]} {v}×" for k, v in sorted(g["telling"].items(), key=lambda x: list(labels).index(x[0])))
        weken = ", ".join(f"week {w}" for w in sorted(g["weken"]))
        refs = " ".join(r for k in labels for r in g["refs"].get(k, []))
        regels.append(f"- {titel(g)}\n  {telling}{' · ' + weken if weken else ''} · {refs}"
                      + (f"\n  “…{g['context']}…”" if g["context"] else ""))
    if bundels:
        regels += ["", "## B. Jurisprudentiebundel(s)",
                   "Lees NIET de hele bundel. Lees per uitspraak alleen de pagina's die hierboven bij 'bundel' staan, met "
                   "lees_bundel(vak, code, van, tot). Gebruik uitspraak(ecli) voor de officiële inhoudsindicatie."]
        for bnd in bundels:
            n = con.execute("SELECT COUNT(*) FROM slides WHERE bron_id = ?", (bnd["id"],)).fetchone()[0]
            regels.append(f"- [{bnd['code']}] {bnd['titel']} ({n} pagina's)")
    else:
        regels += ["", "## B. Jurisprudentiebundel",
                   "Geen bundel gevonden. Staat er een op Canvas, synchroniseer dan: een bestand met 'jurisprudentie' of "
                   "'arresten' in de naam wordt automatisch meegenomen. Gebruik intussen uitspraak(ecli) voor de inhoudsindicatie."]
    tekst = "\n".join(regels)
    if len(tekst) <= max_tekens:
        return tekst
    delen = [tekst[i:i + max_tekens] for i in range(0, len(tekst), max_tekens)]
    deel = max(1, min(deel, len(delen)))
    return f"(Deel {deel} van {len(delen)}{f', haal ook deel {deel + 1} op' if deel < len(delen) else ''})\n\n" + delen[deel - 1]


def lees_bundel(con: sqlite3.Connection, vak_naam: str, code: str, van: int, tot: int | None = None) -> str:
    """Tekst van pagina van..tot (max. 15) uit een bundel of ander slidebestand, met paginaverwijzingen."""
    vak = db.vak_of_fout(con, vak_naam)
    b = con.execute("SELECT id, code, titel FROM bronnen WHERE vak_id = ? AND code = ? AND soort = 'slides'",
                    (vak["id"], code.strip("[] ").upper())).fetchone()
    if not b:
        raise ValueError(f"Geen slide- of bundelbestand {code} in {vak['naam']}.")
    tot = min(tot or van, van + 14)
    rijen = con.execute("SELECT nr, tekst FROM slides WHERE bron_id = ? AND nr BETWEEN ? AND ? ORDER BY nr",
                        (b["id"], van, tot)).fetchall()
    if not rijen:
        return f"Geen pagina's {van}–{tot} in {b['code']}."
    return f"# [{b['code']}] {b['titel']}, p{van}–{tot}\n\n" + "\n\n".join(
        f"▸ [{b['code']} p{r['nr']}]\n{r['tekst'].strip()}" for r in rijen)


def uitspraak(ecli: str, volledig: bool = False) -> str:
    """Haalt een uitspraak op uit de open data van rechtspraak.nl (alleen uitspraken die daar gepubliceerd zijn)."""
    import xml.etree.ElementTree as ET

    import requests
    m = ECLI_RE.search(ecli or "")
    if not m:
        return "Geef een geldig ECLI-nummer, bijv. ECLI:NL:HR:2009:BF9408."
    e = m.group(0).upper()
    link = f"https://uitspraken.rechtspraak.nl/details?id={e}"
    try:
        r = requests.get("https://data.rechtspraak.nl/uitspraken/content", params={"id": e}, timeout=20,
                         headers={"User-Agent": "Studiehulp (studietool)"})
    except Exception as fout:
        return f"rechtspraak.nl niet bereikbaar ({fout}). Controleer zelf: {link}"
    if r.status_code == 404:
        return (f"{e} staat niet in de open data van rechtspraak.nl (oude of niet-gepubliceerde uitspraken ontbreken vaak). "
                "Controleer het nummer, of zoek de vindplaats (NJ, AB) op.")
    if not r.ok:
        return f"rechtspraak.nl gaf fout {r.status_code}. Controleer zelf: {link}"
    try:
        wortel = ET.fromstring(r.content)
    except ET.ParseError:
        return f"Antwoord van rechtspraak.nl niet leesbaar. Controleer zelf: {link}"

    def lokaal(el):
        return el.tag.rsplit("}", 1)[-1]

    def tekst_van(el):
        return re.sub(r"\s+", " ", " ".join(el.itertext())).strip()

    meta: dict[str, list[str]] = {}
    inhoud = volledig_tekst = ""
    for el in wortel.iter():
        naam = lokaal(el)
        if naam in ("creator", "date", "zaaknummer", "subject", "title", "procedure", "type", "hasVersion"):
            t = tekst_van(el)
            if t and t not in meta.setdefault(naam, []):
                meta[naam].append(t)
        elif naam == "inhoudsindicatie" and not inhoud:
            inhoud = tekst_van(el)
        elif naam == "uitspraak" and not volledig_tekst:
            volledig_tekst = tekst_van(el)
    regels = [f"# {e}", f"Bron: {link}"]
    for sleutel, label in (("title", "Titel"), ("creator", "Instantie"), ("date", "Datum"), ("zaaknummer", "Zaaknummer"),
                           ("subject", "Rechtsgebied"), ("procedure", "Procedure"), ("hasVersion", "Vindplaatsen")):
        if meta.get(sleutel):
            regels.append(f"{label}: {'; '.join(meta[sleutel][:6])}")
    regels += ["", "## Inhoudsindicatie (door de rechtspraak zelf)", inhoud or "(geen inhoudsindicatie gepubliceerd)"]
    if volledig:
        regels += ["", "## Uitspraak", volledig_tekst[:50000] or "(geen tekst gepubliceerd)"]
    return "\n".join(regels)

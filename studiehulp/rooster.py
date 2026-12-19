"""Koppeling met het EUR-rooster (MyTimetable, timetables.eur.nl).

MyTimetable geeft een persoonlijke agendalink (iCal). De app haalt die op, zet colleges en tentamens in de planning
en houdt ze bij: verandert een tijd of zaal, dan verandert de planning mee. Hand-geplande collegetaken op dezelfde
dag van hetzelfde vak worden dan vervangen, zodat er geen dubbele colleges staan.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

import requests

from . import db, planning

TENTAMEN_RE = re.compile(r"tentamen|exam|toets|hertentamen|resit", re.I)
COLLEGE_RE = re.compile(r"college|lecture|werkgroep|tutorial|seminar|practicum|vmo|responsie", re.I)
CODE_RE = re.compile(r"\b([A-Z]{1,4}\d{3}[A-Z]?)\b")


def _ontvouw(tekst: str) -> list[str]:
    regels: list[str] = []
    for r in tekst.replace("\r\n", "\n").split("\n"):
        if r[:1] in (" ", "\t") and regels:
            regels[-1] += r[1:]
        else:
            regels.append(r)
    return regels


def _ontsnap(w: str) -> str:
    return w.replace("\\n", "\n").replace("\\N", "\n").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\")


def _tijd(waarde: str, params: str) -> datetime | date:
    w = waarde.strip()
    if "VALUE=DATE" in params.upper() or re.fullmatch(r"\d{8}", w):
        return datetime.strptime(w[:8], "%Y%m%d").date()
    if w.endswith("Z"):
        return datetime.strptime(w, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc).astimezone()
    # TZID=Europe/Amsterdam of zwevende tijd: als lokale tijd lezen
    return datetime.strptime(w[:15], "%Y%m%dT%H%M%S")


def lees_ics(tekst: str) -> list[dict]:
    uit, ev = [], None
    for r in _ontvouw(tekst):
        if r == "BEGIN:VEVENT":
            ev = {}
        elif r == "END:VEVENT":
            if ev is not None and ev.get("start"):
                uit.append(ev)
            ev = None
        elif ev is not None and ":" in r:
            sleutel, waarde = r.split(":", 1)
            naam, _, params = sleutel.partition(";")
            naam = naam.upper()
            try:
                if naam == "DTSTART":
                    ev["start"] = _tijd(waarde, params)
                elif naam == "DTEND":
                    ev["eind"] = _tijd(waarde, params)
                elif naam in ("SUMMARY", "LOCATION", "DESCRIPTION", "UID"):
                    ev[naam.lower()] = _ontsnap(waarde).strip()
                elif naam == "STATUS":
                    ev["status"] = waarde.strip().upper()
            except ValueError:
                pass
    return [e for e in uit if e.get("status") != "CANCELLED"]


def _vakcodes(con: sqlite3.Connection) -> dict[int, set[str]]:
    codes: dict[int, set[str]] = {}
    for vid, titel in con.execute("SELECT vak_id, titel FROM bronnen UNION ALL SELECT vak_id, titel FROM panopto_sessies"):
        for c in re.findall(r"\b(R[A-Z]\d{3})\b", titel or ""):
            codes.setdefault(vid, set()).add(c.upper())
    return codes


def _vak_voor(ev: dict, vakken: list, codes: dict[int, set[str]]):
    tekst = f"{ev.get('summary', '')} {ev.get('description', '')}"
    gevonden = {c.upper() for c in CODE_RE.findall(tekst)}
    for v in vakken:
        if codes.get(v["id"], set()) & gevonden:
            return v
    laag = tekst.lower()
    for v in sorted(vakken, key=lambda v: -len(v["naam"])):
        naam = v["naam"].lower()
        varianten = {naam, naam.replace("-", " "), naam.replace("staats-bestuursrecht", "staats- en bestuursrecht")}
        if any(x in laag for x in varianten):
            return v
    return None


def _onderwijsweek(vak, dag: date) -> int | None:
    if not vak["week1_start"]:
        return None
    try:
        w1 = date.fromisoformat(str(vak["week1_start"])[:10])
    except ValueError:
        return None
    w1 -= timedelta(days=w1.weekday())
    return (dag - w1).days // 7 + 1 if dag >= w1 else None


def synchroniseer(con: sqlite3.Connection, url: str, log=print) -> str:
    planning.zorg_voor_schema(con)
    r = requests.get(url.replace("webcal://", "https://"), timeout=30,
                     headers={"User-Agent": "Mozilla/5.0 Studiehulp"})
    r.raise_for_status()
    if "BEGIN:VCALENDAR" not in r.text[:500]:
        raise RuntimeError("Deze link geeft geen agenda (iCal) terug. Kopieer in MyTimetable de link bij "
                           "'Koppel agenda' / 'Connect to calendar'.")
    events = lees_ics(r.text)
    vakken = [v for v in con.execute("SELECT * FROM vakken")]
    codes = _vakcodes(con)
    vandaag = date.today()
    nieuw, vervangen, onbekend = [], 0, 0
    for ev in events:
        s, e = ev["start"], ev.get("eind")
        dag = s.date() if isinstance(s, datetime) else s
        if dag < vandaag - timedelta(days=1):
            continue
        vak = _vak_voor(ev, vakken, codes)
        titel = ev.get("summary") or "Activiteit"
        soort = "tentamen" if TENTAMEN_RE.search(titel) else "college"
        if vak is None:
            onbekend += 1
            if soort != "tentamen":
                continue   # ander vak (bijv. inactief of niet in de app): niet in je planning
        minuten = int(((e - s).total_seconds() // 60)) if isinstance(s, datetime) and isinstance(e, datetime) else 0
        tijd = s.strftime("%H:%M") if isinstance(s, datetime) else ""
        details = " · ".join(x for x in (ev.get("location", ""), "uit MyTimetable") if x)
        nieuw.append({"datum": dag.isoformat(), "vak_id": vak["id"] if vak else None, "titel": titel, "details": details,
                      "soort": soort, "minuten": max(minuten, 0), "tijd": tijd, "uid": ev.get("uid") or f"{dag}-{titel}",
                      "week": (9 if soort == "tentamen" else _onderwijsweek(vak, dag)) if vak else None,
                      "origineel": titel})
    # oude roosteritems vervangen
    con.execute("DELETE FROM planning WHERE bron LIKE 'rooster:%' AND datum >= ?", ((vandaag - timedelta(days=1)).isoformat(),))
    for n in nieuw:
        if n["vak_id"]:
            # hand-geplande colleges/tentamens van hetzelfde vak op dezelfde dag vervangen
            oud = con.execute("""SELECT id, onderwijsweek, titel FROM planning WHERE vak_id = ? AND datum = ? AND soort = ?
                                 AND (bron IS NULL OR bron = '' OR bron = 'vervangen:rooster')""",
                              (n["vak_id"], n["datum"], n["soort"])).fetchall()
            for o in oud:
                if n["soort"] == "college":
                    n["week"] = o["onderwijsweek"] or n["week"]
                    if re.match(r"College \d+:", o["titel"]):
                        n["titel"] = o["titel"]   # het onderwerp uit de syllabus houden
                        n["details"] = f"{n['details']} ({n['origineel']})"
                if o["titel"] and not con.execute("SELECT 1 FROM planning WHERE id = ? AND bron = 'vervangen:rooster'", (o["id"],)).fetchone():
                    vervangen += 1
                # verborgen bewaren: zo blijft het onderwerp beschikbaar bij de volgende keer bijwerken
                con.execute("UPDATE planning SET bron = 'vervangen:rooster', verwijderd = COALESCE(verwijderd, ?) WHERE id = ?",
                            (db.nu(), o["id"]))
        if n["soort"] == "college" and n["week"] and not re.match(r"College \d+:", n["titel"]):
            n["titel"] = f"College {n['week']}: {n['titel']}"
        con.execute("""INSERT INTO planning (datum, vak_id, onderwijsweek, titel, details, soort, minuten, tijd, volgorde, bron)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (n["datum"], n["vak_id"], n["week"], n["titel"], n["details"], n["soort"], n["minuten"], n["tijd"], -1,
                     "rooster:" + n["uid"]))
    con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('rooster_laatst', ?)", (db.nu(),))
    con.commit()
    uit = (f"Rooster bijgewerkt: {len(nieuw)} activiteit(en) uit MyTimetable in je planning"
           + (f", {vervangen} zelf geplande college(s) vervangen" if vervangen else "")
           + (f"; {onbekend} activiteit(en) van vakken die niet in de app staan overgeslagen" if onbekend else "") + ".")
    log(uit)
    return uit


def url(con: sqlite3.Connection) -> str:
    r = con.execute("SELECT waarde FROM meta WHERE sleutel = 'rooster_url'").fetchone()
    return r[0] if r else ""


def zet_url(con: sqlite3.Connection, nieuw: str) -> None:
    nieuw = (nieuw or "").strip()
    if nieuw and not re.match(r"^(https?|webcal)://", nieuw):
        raise ValueError("Dat is geen geldige link.")
    if nieuw:
        con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('rooster_url', ?)", (nieuw,))
    else:
        con.execute("DELETE FROM meta WHERE sleutel = 'rooster_url'")
        con.execute("DELETE FROM planning WHERE bron LIKE 'rooster:%'")
    con.commit()

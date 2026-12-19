"""Studieplanning: taken per dag, per vak en per (onderwijs)week.

Een taak verwijderen is altijd omkeerbaar (zacht verwijderen), en voordat een hele planning wordt vervangen
bewaart de app een reservekopie. Zo raak je een planning niet meer per ongeluk kwijt.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS planning (
    id INTEGER PRIMARY KEY,
    datum TEXT NOT NULL,
    vak_id INTEGER REFERENCES vakken(id) ON DELETE SET NULL,
    onderwijsweek INTEGER,
    titel TEXT NOT NULL,
    details TEXT NOT NULL DEFAULT '',
    soort TEXT NOT NULL DEFAULT 'studie',
    minuten INTEGER NOT NULL DEFAULT 60,
    tijd TEXT NOT NULL DEFAULT '',
    volgorde INTEGER NOT NULL DEFAULT 0,
    klaar TEXT,
    verwijderd TEXT
);
CREATE TABLE IF NOT EXISTS planning_reserve (
    id INTEGER PRIMARY KEY,
    tijd TEXT NOT NULL,
    reden TEXT NOT NULL,
    inhoud TEXT NOT NULL
);
"""

SOORTEN = ("lezen", "webcast", "jurisprudentie", "college", "oefenen", "herhalen", "toets", "tentamen", "vrij", "studie")


def zorg_voor_schema(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    kolommen = {r[1] for r in con.execute("PRAGMA table_info(planning)")}
    if "bron" not in kolommen:
        con.execute("ALTER TABLE planning ADD COLUMN bron TEXT")
    con.commit()


def _rij(r) -> dict:
    d = dict(r)
    d["klaar"] = bool(d["klaar"])
    return d


def _alle(con, ook_verwijderd=False) -> list[dict]:
    q = """SELECT p.*, k.naam AS vak FROM planning p LEFT JOIN vakken k ON k.id = p.vak_id"""
    if not ook_verwijderd:
        q += " WHERE p.verwijderd IS NULL"
    return [_rij(r) for r in con.execute(q + " ORDER BY p.datum, p.volgorde, p.id")]


def reserve(con: sqlite3.Connection, reden: str) -> None:
    items = _alle(con)
    if items:
        con.execute("INSERT INTO planning_reserve (tijd, reden, inhoud) VALUES (?,?,?)",
                    (db.nu(), reden, json.dumps(items, ensure_ascii=False)))
        con.commit()


def _vak_id(con, naam: str | None):
    if not naam:
        return None
    return db.vak_of_fout(con, naam)["id"]


def sla_op(con: sqlite3.Connection, taken: list[dict], vervang: bool = False) -> str:
    """Voegt taken toe (of vervangt de hele planning; de oude blijft als reservekopie bewaard)."""
    zorg_voor_schema(con)
    rijen = []
    for i, t in enumerate(taken):
        try:
            d = date.fromisoformat(str(t["datum"]))
        except (KeyError, ValueError):
            raise ValueError(f"Taak {i + 1}: 'datum' moet JJJJ-MM-DD zijn.")
        if not str(t.get("titel") or "").strip():
            raise ValueError(f"Taak {i + 1}: 'titel' ontbreekt.")
        soort = t.get("soort") or "studie"
        if soort not in SOORTEN:
            raise ValueError(f"Taak {i + 1}: onbekende soort '{soort}'. Kies uit: {', '.join(SOORTEN)}.")
        rijen.append((d.isoformat(), _vak_id(con, t.get("vak")), t.get("onderwijsweek"), t["titel"].strip(),
                      str(t.get("details") or "").strip(), soort, int(t["minuten"]) if t.get("minuten") is not None else 60, str(t.get("tijd") or ""), i,
                      db.nu() if t.get("klaar") else None))
    if vervang:
        reserve(con, "vervangen door nieuwe planning")
        con.execute("DELETE FROM planning")
    con.executemany("""INSERT INTO planning (datum, vak_id, onderwijsweek, titel, details, soort, minuten, tijd, volgorde, klaar)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""", rijen)
    con.commit()
    uren = sum(r[6] for r in rijen if r[5] not in ("college", "tentamen", "vrij")) / 60
    return (f"{len(rijen)} taken {'in een nieuwe planning gezet' if vervang else 'toegevoegd'} ({uren:.0f} uur). "
            "De student ziet ze in de app onder Planning en op het dashboard."
            + (" De vorige planning staat als reservekopie bewaard." if vervang else ""))


def overzicht(con: sqlite3.Connection) -> dict:
    zorg_voor_schema(con)
    items = _alle(con)
    vandaag = date.today().isoformat()
    per_vak: dict[str, dict] = {}
    for t in items:
        if t["soort"] in ("vrij", "tentamen", "college"):
            continue
        v = per_vak.setdefault(t["vak"] or "Algemeen", {"taken": 0, "klaar": 0, "minuten": 0, "klaar_minuten": 0, "achter": 0})
        v["taken"] += 1
        v["minuten"] += t["minuten"]
        if t["klaar"]:
            v["klaar"] += 1
            v["klaar_minuten"] += t["minuten"]
        elif t["datum"] < vandaag:
            v["achter"] += 1
    weg = con.execute("SELECT COUNT(*) FROM planning WHERE verwijderd IS NOT NULL AND COALESCE(bron, '') != 'vervangen:rooster'").fetchone()[0]
    res = [dict(r) for r in con.execute("SELECT id, tijd, reden, length(inhoud) AS grootte FROM planning_reserve ORDER BY id DESC LIMIT 10")]
    return {"taken": items, "vandaag": vandaag, "per_vak": per_vak, "verwijderd": weg, "reserves": res}


def lees(con: sqlite3.Connection, vanaf: str = "", tot: str = "") -> str:
    """Tekstversie voor Claude."""
    o = overzicht(con)
    taken = [t for t in o["taken"] if (not vanaf or t["datum"] >= vanaf) and (not tot or t["datum"] <= tot)]
    if not taken:
        return "Er staat (in deze periode) niets in de planning."
    regels, dag = [], None
    for t in taken:
        if t["datum"] != dag:
            dag = t["datum"]
            regels.append(f"\n{datetime.fromisoformat(dag).strftime('%a %d-%m-%Y')}")
        regels.append(f"- [{'x' if t['klaar'] else ' '}] ({t['id']}) {t['vak'] or 'Algemeen'}: {t['titel']} ({t['minuten']} min)"
                      + (f" – {t['details']}" if t["details"] else ""))
    stand = "; ".join(f"{v}: {d['klaar']}/{d['taken']} klaar, {d['achter']} achterstallig" for v, d in o["per_vak"].items())
    return f"Stand: {stand}\n" + "\n".join(regels)


def werk_bij(con: sqlite3.Connection, taak_id: int, velden: dict) -> dict:
    zorg_voor_schema(con)
    sets, waarden = [], []
    if "klaar" in velden:
        sets.append("klaar = ?")
        waarden.append(db.nu() if velden["klaar"] else None)
    if "datum" in velden:
        sets.append("datum = ?")
        waarden.append(date.fromisoformat(velden["datum"]).isoformat())
    for k in ("titel", "details"):
        if k in velden:
            sets.append(f"{k} = ?")
            waarden.append(str(velden[k]))
    if "minuten" in velden:
        sets.append("minuten = ?")
        waarden.append(int(velden["minuten"]))
    if "verwijderd" in velden:
        sets.append("verwijderd = ?")
        waarden.append(db.nu() if velden["verwijderd"] else None)
    if sets:
        con.execute(f"UPDATE planning SET {', '.join(sets)} WHERE id = ?", (*waarden, taak_id))
        con.commit()
    r = con.execute("SELECT p.*, k.naam AS vak FROM planning p LEFT JOIN vakken k ON k.id = p.vak_id WHERE p.id = ?", (taak_id,)).fetchone()
    return _rij(r) if r else {}


def achterstand_naar(con: sqlite3.Connection, datum: str) -> int:
    """Zet alle open taken van vóór vandaag op de gegeven datum."""
    zorg_voor_schema(con)
    cur = con.execute("""UPDATE planning SET datum = ? WHERE verwijderd IS NULL AND klaar IS NULL AND datum < ?
                         AND soort NOT IN ('college', 'tentamen', 'vrij')""", (datum, date.today().isoformat()))
    con.commit()
    return cur.rowcount


def herstel(con: sqlite3.Connection, reserve_id: int | None = None) -> str:
    """Zonder reserve_id: zet zacht verwijderde taken terug. Met reserve_id: zet die reservekopie terug."""
    zorg_voor_schema(con)
    if reserve_id is None:
        n = con.execute("UPDATE planning SET verwijderd = NULL WHERE verwijderd IS NOT NULL AND COALESCE(bron, '') != 'vervangen:rooster'").rowcount
        con.commit()
        return f"{n} taak/taken teruggezet."
    r = con.execute("SELECT inhoud FROM planning_reserve WHERE id = ?", (reserve_id,)).fetchone()
    if not r:
        raise ValueError("Die reservekopie bestaat niet.")
    reserve(con, "voor het terugzetten van een reservekopie")
    con.execute("DELETE FROM planning")
    for t in json.loads(r["inhoud"]):
        con.execute("""INSERT INTO planning (datum, vak_id, onderwijsweek, titel, details, soort, minuten, tijd, volgorde, klaar)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (t["datum"], t.get("vak_id"), t.get("onderwijsweek"), t["titel"], t.get("details", ""), t.get("soort", "studie"),
                     t.get("minuten", 60), t.get("tijd", ""), t.get("volgorde", 0), db.nu() if t.get("klaar") else None))
    con.commit()
    return "Reservekopie teruggezet."


def ics(con: sqlite3.Connection) -> str:
    """Agendabestand (.ics) met een blok per taak; zonder tijd wordt het een hele-dag-item."""
    zorg_voor_schema(con)
    regels = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Studiehulp//Planning//NL", "CALSCALE:GREGORIAN",
              "X-WR-CALNAME:Studieplanning"]
    stamp = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")

    def esc(s: str) -> str:
        return s.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")

    for t in _alle(con):
        if str(t.get("bron") or "").startswith("rooster:"):
            continue   # staat al in je agenda via de MyTimetable-koppeling
        d = date.fromisoformat(t["datum"])
        regels += ["BEGIN:VEVENT", f"UID:studiehulp-{t['id']}@lokaal", f"DTSTAMP:{stamp}"]
        if t["tijd"] and len(t["tijd"]) >= 4:
            begin = datetime.combine(d, datetime.strptime(t["tijd"][:5], "%H:%M").time())
            eind = begin + timedelta(minutes=t["minuten"])
            regels += [f"DTSTART;TZID=Europe/Amsterdam:{begin:%Y%m%dT%H%M%S}", f"DTEND;TZID=Europe/Amsterdam:{eind:%Y%m%dT%H%M%S}"]
        else:
            regels += [f"DTSTART;VALUE=DATE:{d:%Y%m%d}", f"DTEND;VALUE=DATE:{d + timedelta(days=1):%Y%m%d}"]
        regels += [f"SUMMARY:{esc((t['vak'] + ': ' if t['vak'] else '') + t['titel'])}",
                   f"DESCRIPTION:{esc(t['details'])}", "END:VEVENT"]
    regels.append("END:VCALENDAR")
    return "\r\n".join(regels) + "\r\n"

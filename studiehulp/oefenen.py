"""Oefenen in de app zelf: quiz, flashcards, herhalen, toets op tijd en een snelronde.

Vragen komen uit twee bronnen:
- de tabel `vragen` (door Claude opgeslagen met sla_vragen_op);
- de secties '## Oefenvragen' en '## Antwoorden' van de nieuwste versie van elke samenvatting.
  Die worden hier ingelezen en bijgehouden (kolom `herkomst`), zodat ook die vragen in het
  herhaalsysteem (Leitner-dozen) meedoen.

Spelelementen: XP, niveau, reeks (dagen op rij), dagdoel, combo's en badges.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
from datetime import date, datetime, timedelta

from . import db
from .materiaal import INTERVAL_DAGEN

DAGDOEL = 20
SCHEMA = """
CREATE TABLE IF NOT EXISTS oefen_log (
    id INTEGER PRIMARY KEY,
    tijd TEXT NOT NULL,
    dag TEXT NOT NULL,
    vraag_id INTEGER,
    modus TEXT NOT NULL,
    score REAL NOT NULL,
    xp INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS oefen_log_dag ON oefen_log(dag);
CREATE TABLE IF NOT EXISTS oefen_sessies (
    id INTEGER PRIMARY KEY,
    tijd TEXT NOT NULL,
    modus TEXT NOT NULL,
    bereik TEXT NOT NULL,
    goed REAL NOT NULL,
    totaal INTEGER NOT NULL,
    cijfer REAL,
    punten INTEGER NOT NULL DEFAULT 0,
    seconden INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS oefen_badges (
    code TEXT PRIMARY KEY,
    tijd TEXT NOT NULL
);
-- Leerlijn per vak: de volgorde waarin een docent de onderwerpen zou behandelen, met een korte inleiding.
CREATE TABLE IF NOT EXISTS leerlijn (
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    onderwerp TEXT NOT NULL,
    volgorde INTEGER NOT NULL DEFAULT 0,
    week INTEGER,
    inleiding TEXT NOT NULL DEFAULT '',
    leerdoel TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (vak_id, onderwerp)
);
"""

BADGES = {
    "eerste": ("Eerste stap", "Je eerste vraag beantwoord"),
    "combo10": ("Op dreef", "10 goed op rij"),
    "combo25": ("Onstuitbaar", "25 goed op rij"),
    "dagdoel": ("Dagdoel", f"{DAGDOEL} vragen op één dag"),
    "reeks3": ("Drie dagen", "3 dagen op rij geoefend"),
    "reeks7": ("Week vol", "7 dagen op rij geoefend"),
    "honderd": ("Honderd", "100 vragen goed"),
    "vijfhonderd": ("Vijfhonderd", "500 vragen goed"),
    "toets8": ("Toetskampioen", "Toets op tijd met een 8 of hoger"),
    "snel15": ("Bliksem", "15 goed in één snelronde"),
    "beheerst": ("Beheerst", "Een vraag naar doos 5 gebracht"),
    "allevakken": ("Breed", "Alle vakken in één sessie gemengd"),
}


def zorg_voor_schema(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    kolommen = {r[1] for r in con.execute("PRAGMA table_info(vragen)")}
    if "herkomst" not in kolommen:
        con.execute("ALTER TABLE vragen ADD COLUMN herkomst TEXT")
    if "begeleiding" not in kolommen:   # stappen, voorbeeld, uitleg per optie en niveau voor begeleid oefenen (JSON)
        con.execute("ALTER TABLE vragen ADD COLUMN begeleiding TEXT")
    con.execute("CREATE INDEX IF NOT EXISTS vragen_herkomst ON vragen(vak_id, herkomst)")
    con.commit()


# ------------------------------------------------------------------ vragen uit samenvattingen

_SECTIE_RE = re.compile(r"(?m)^##\s+(.+?)\s*$")
_VRAAG_KOP_RE = re.compile(r"(?m)^\*\*Vraag\s+(\d+)(?:\s*\(([^)]*)\))?\.?\*\*\.?\s*")
_OPTIE_RE = re.compile(r"(?m)^\s*[-*]\s*([A-F])[.)]\s+(.+?)\s*$")
_ANTW_KOP_RE = re.compile(r"(?m)^\*\*(\d+)\.(?:\s*([A-F]))?\.?\*\*\.?\s*")


def _secties(md: str) -> dict[str, str]:
    delen = _SECTIE_RE.split(md)
    uit = {}
    for i in range(1, len(delen) - 1, 2):
        uit[delen[i].strip().lower()] = delen[i + 1]
    return uit


def _schoon(t: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", t).strip()


def lees_oefenvragen(md: str) -> list[dict]:
    """Haalt de vragen uit '## Oefenvragen' en koppelt ze aan '## Antwoorden'."""
    s = _secties(md)
    vragen_md = next((v for k, v in s.items() if k.startswith("oefenvragen")), "")
    antw_md = next((v for k, v in s.items() if k.startswith("antwoorden")), "")
    if not vragen_md:
        return []
    antwoorden: dict[int, tuple[str, str]] = {}
    koppen = list(_ANTW_KOP_RE.finditer(antw_md))
    for i, m in enumerate(koppen):
        eind = koppen[i + 1].start() if i + 1 < len(koppen) else len(antw_md)
        uitleg = re.sub(r"^(?:\[[^\]]+\]\s*)+\.?\s*", "", _schoon(antw_md[m.end():eind]))   # losse bronverwijzing vooraan
        antwoorden[int(m.group(1))] = ((m.group(2) or "").upper(), uitleg)
    uit = []
    koppen = list(_VRAAG_KOP_RE.finditer(vragen_md))
    for i, m in enumerate(koppen):
        eind = koppen[i + 1].start() if i + 1 < len(koppen) else len(vragen_md)
        blok = vragen_md[m.end():eind]
        opties = [(o.group(1), o.group(2).strip()) for o in _OPTIE_RE.finditer(blok)]
        eerste_optie = _OPTIE_RE.search(blok)
        tekst = _schoon(blok[:eerste_optie.start()] if eerste_optie else blok)
        tekst = re.sub(r"(?m)^\s*\*.*?\*\s*$", "", tekst) if not tekst else tekst   # losse cursieve noot
        nr = int(m.group(1))
        letter, uitleg = antwoorden.get(nr, ("", ""))
        if not tekst:
            continue
        if opties and letter:
            juist = next((t for l, t in opties if l == letter), "")
            uit.append({"nr": nr, "soort": "mc", "vraag": tekst, "opties": [f"{l}. {t}" for l, t in opties],
                        "antwoord": f"{letter}. {juist}", "toelichting": uitleg})
        elif uitleg:
            uit.append({"nr": nr, "soort": "open", "vraag": tekst, "opties": [], "antwoord": uitleg, "toelichting": ""})
    return uit


def synchroniseer_samenvattingen(con: sqlite3.Connection) -> int:
    """Houdt de vragen uit de nieuwste versie van elke samenvatting bij in de tabel `vragen`."""
    zorg_voor_schema(con)
    nieuwste = con.execute(
        """SELECT s.* FROM samenvattingen s JOIN (SELECT vak_id, niveau, sleutel, MAX(versie) v FROM samenvattingen
           GROUP BY vak_id, niveau, sleutel) m ON m.vak_id = s.vak_id AND m.niveau = s.niveau AND m.sleutel = s.sleutel
           AND m.v = s.versie""").fetchall()
    gewijzigd = 0
    vandaag = date.today().isoformat()
    for sv in nieuwste:
        prefix = f"samenvatting:{sv['niveau']}:{sv['sleutel']}:"
        week = int(sv["sleutel"]) if sv["niveau"] == "week" and str(sv["sleutel"]).isdigit() else None
        onderwerp = sv["sleutel"] if sv["niveau"] == "onderwerp" else ("Totaal" if sv["niveau"] == "totaal" else None)
        gezien = set()
        for v in lees_oefenvragen(sv["inhoud"]):
            herkomst = f"{prefix}{v['nr']}"
            gezien.add(herkomst)
            opties = json.dumps(v["opties"], ensure_ascii=False) if v["opties"] else ""
            r = con.execute("SELECT id, vraag, opties, antwoord, toelichting FROM vragen WHERE vak_id = ? AND herkomst = ?",
                            (sv["vak_id"], herkomst)).fetchone()
            if r:
                if (r["vraag"], r["opties"], r["antwoord"], r["toelichting"]) != (v["vraag"], opties, v["antwoord"], v["toelichting"]):
                    con.execute("""UPDATE vragen SET vraag = ?, opties = ?, antwoord = ?, toelichting = ?, soort = ?,
                                   week = ?, onderwerp = ? WHERE id = ?""",
                                (v["vraag"], opties, v["antwoord"], v["toelichting"], v["soort"], week, onderwerp, r["id"]))
                    gewijzigd += 1
            else:
                con.execute("""INSERT INTO vragen (vak_id, week, onderwerp, soort, vraag, opties, antwoord, toelichting,
                               bronnen, volgende_keer, aangemaakt, herkomst) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                            (sv["vak_id"], week, onderwerp, v["soort"], v["vraag"], opties, v["antwoord"], v["toelichting"],
                             f"{sv['niveau']} {sv['sleutel']}", vandaag, db.nu(), herkomst))
                gewijzigd += 1
        # vragen die uit een nieuwere versie verdwenen zijn
        for r in con.execute("SELECT id, herkomst FROM vragen WHERE vak_id = ? AND herkomst LIKE ?",
                             (sv["vak_id"], prefix + "%")).fetchall():
            if r["herkomst"] not in gezien:
                con.execute("DELETE FROM vragen WHERE id = ?", (r["id"],))
                gewijzigd += 1
    con.commit()
    return gewijzigd


# ------------------------------------------------------------------ vragen selecteren

def juiste_index(opties: list[str], antwoord: str) -> int:
    """Welke optie is juist? Werkt met 'B', 'B. tekst' of de optietekst zelf."""
    a = (antwoord or "").strip()
    m = re.match(r"^\(?([A-Fa-f])(?:[.):\s]|$)", a)
    if m:
        letter = m.group(1).upper()
        for i, o in enumerate(opties):
            if re.match(rf"^\(?{letter}[.)]\s", o.strip()):
                return i
        i = ord(letter) - 65
        if 0 <= i < len(opties):
            return i
    norm = lambda t: re.sub(r"^\(?[A-F][.)]\s*", "", t.strip(), flags=re.I).strip().lower().rstrip(".")
    for i, o in enumerate(opties):
        if norm(o) == norm(a) or (len(norm(a)) > 8 and norm(a) in norm(o)):
            return i
    return -1


def _als_kaart(r: sqlite3.Row, vaknaam: str) -> dict:
    opties = []
    if r["opties"]:
        try:
            opties = json.loads(r["opties"])
        except ValueError:
            opties = [o.strip() for o in r["opties"].split("|") if o.strip()]
    soort = r["soort"]
    juist = juiste_index(opties, r["antwoord"]) if opties else -1
    if soort == "mc" and juist < 0:
        soort = "open"          # opties en antwoord passen niet bij elkaar: dan maar zelf beoordelen
    return {"id": r["id"], "vak": vaknaam, "week": r["week"], "onderwerp": r["onderwerp"], "soort": soort,
            "vraag": r["vraag"], "opties": opties if soort == "mc" else [], "juist": juist,
            "antwoord": r["antwoord"], "toelichting": r["toelichting"], "bronnen": r["bronnen"], "doos": r["doos"],
            "begeleiding": _begeleiding(r, len(opties) if soort == "mc" else 0)}


def _begeleiding(r: sqlite3.Row, n_opties: int) -> dict | None:
    """Alleen wat er echt is: lege stappen, uitleg of voorbeelden laten we weg in plaats van ze op te vullen."""
    try:
        b = json.loads(r["begeleiding"] or "null") if "begeleiding" in r.keys() else None
    except ValueError:
        b = None
    if not isinstance(b, dict):
        return None
    stappen = [{k: str(x.get(k) or "").strip() for k in ("vraag", "hint", "antwoord", "uitleg")}
               for x in b.get("stappen") or [] if isinstance(x, dict) and (x.get("vraag") or x.get("antwoord"))]
    per_optie = [str(x or "").strip() for x in (b.get("uitleg_per_optie") or [])][:n_opties] if n_opties else []
    uit = {"niveau": b.get("niveau") if b.get("niveau") in (1, 2, 3) else None, "stappen": stappen,
           "voorbeeld": str(b.get("voorbeeld") or "").strip(), "kern": str(b.get("kern") or "").strip(),
           "uitleg_per_optie": per_optie if any(per_optie) else []}
    return uit if any([uit["niveau"], stappen, uit["voorbeeld"], uit["kern"], uit["uitleg_per_optie"]]) else None


def begeleid(con: sqlite3.Connection, bereik: dict) -> dict:
    """Vragen per onderwerp, in de volgorde waarin een docent de stof zou behandelen: eerst de leerlijn van het vak
    (als Claude die heeft vastgelegd), anders op week. Binnen een onderwerp van basis naar tentamenniveau."""
    synchroniseer_samenvattingen(con)
    zorg_voor_schema(con)
    waar, params = bereik_filter(bereik)
    rijen = con.execute(f"""SELECT q.*, k.naam AS vaknaam FROM vragen q JOIN vakken k ON k.id = q.vak_id WHERE {waar}""", params).fetchall()
    lijn = {(r["vaknaam"], r["onderwerp"]): r for r in con.execute(
        "SELECT l.*, k.naam AS vaknaam FROM leerlijn l JOIN vakken k ON k.id = l.vak_id")}
    groepen: dict[tuple, dict] = {}
    for r in rijen:
        k = _als_kaart(r, r["vaknaam"])
        ond = (r["onderwerp"] or "").strip() or (f"Week {r['week']}" if r["week"] is not None else "Overig")
        g = groepen.setdefault((r["vaknaam"], ond), {"vak": r["vaknaam"], "onderwerp": ond, "weken": set(), "vragen": []})
        if r["week"] is not None:
            g["weken"].add(r["week"])
        g["vragen"].append(k)
    uit = []
    for (vak, ond), g in groepen.items():
        l = lijn.get((vak, ond))
        weken = sorted(g["weken"])
        niveau = lambda k: (k["begeleiding"] or {}).get("niveau") or (2 if k["soort"] == "open" else 1)  # noqa: E731
        g["vragen"].sort(key=lambda k: (niveau(k), k["soort"] == "casus", k["week"] if k["week"] is not None else 99, k["id"]))
        uit.append({"vak": vak, "onderwerp": ond, "week": l["week"] if l and l["week"] is not None else (weken[0] if weken else None),
                    "volgorde": l["volgorde"] if l else None, "inleiding": l["inleiding"] if l else "", "leerdoel": l["leerdoel"] if l else "",
                    "vragen": g["vragen"], "begeleid": sum(1 for k in g["vragen"] if k["begeleiding"] and k["begeleiding"]["stappen"])})
    uit.sort(key=lambda o: (o["vak"], o["volgorde"] is None, o["volgorde"] if o["volgorde"] is not None else 0,
                            o["week"] if o["week"] is not None else 99, o["onderwerp"].startswith(("Week ", "Overig")), o["onderwerp"]))
    return {"onderwerpen": uit, "totaal": len(rijen)}


def sla_leerlijn_op(con: sqlite3.Connection, vak_id: int, onderwerpen: list[dict]) -> int:
    zorg_voor_schema(con)
    n = 0
    for i, o in enumerate(onderwerpen):
        naam = str(o.get("onderwerp") or "").strip()
        if not naam:
            continue
        week = o.get("week")
        con.execute("""INSERT INTO leerlijn (vak_id, onderwerp, volgorde, week, inleiding, leerdoel) VALUES (?,?,?,?,?,?)
                       ON CONFLICT(vak_id, onderwerp) DO UPDATE SET volgorde=excluded.volgorde, week=excluded.week,
                       inleiding=excluded.inleiding, leerdoel=excluded.leerdoel""",
                    (vak_id, naam, int(o.get("volgorde", i + 1)), int(week) if str(week).isdigit() else None,
                     str(o.get("inleiding") or "").strip(), str(o.get("leerdoel") or "").strip()))
        n += 1
    con.commit()
    return n


def bereik_filter(bereik: dict) -> tuple[str, list]:
    """bereik: {"vakken": [naam, ...] (leeg = alle), "weken": [n, ...], "onderwerp": str} -> SQL."""
    waar, params = ["1=1"], []
    vakken = [v for v in (bereik.get("vakken") or []) if v]
    if vakken:
        waar.append(f"k.naam IN ({','.join('?' * len(vakken))})")
        params += vakken
    weken = [int(w) for w in (bereik.get("weken") or []) if str(w).lstrip("-").isdigit()]
    if weken:
        waar.append(f"q.week IN ({','.join('?' * len(weken))})")
        params += weken
    if bereik.get("onderwerp"):
        waar.append("q.onderwerp = ?")
        params.append(bereik["onderwerp"])
    return " AND ".join(waar), params


def sessie(con: sqlite3.Connection, modus: str, bereik: dict, aantal: int = 20) -> dict:
    synchroniseer_samenvattingen(con)
    waar, params = bereik_filter(bereik)
    vandaag = date.today().isoformat()
    rijen = con.execute(f"""SELECT q.*, k.naam AS vaknaam FROM vragen q JOIN vakken k ON k.id = q.vak_id
                            WHERE {waar}""", params).fetchall()
    kaarten = [_als_kaart(r, r["vaknaam"]) for r in rijen]
    aan_de_beurt = {r["id"] for r in rijen if not r["volgende_keer"] or r["volgende_keer"] <= vandaag}
    doos = {r["id"]: r["doos"] for r in rijen}

    def gemengd(lijst):
        """Vakken om en om, zodat een gemengde sessie niet eerst alles van één vak geeft."""
        per_vak: dict[str, list] = {}
        for k in lijst:
            per_vak.setdefault(k["vak"], []).append(k)
        for l in per_vak.values():
            random.shuffle(l)
        uit = []
        while any(per_vak.values()):
            for v in list(per_vak):
                if per_vak[v]:
                    uit.append(per_vak[v].pop())
        return uit

    if modus in ("quiz", "toets", "snel"):
        mc = [k for k in kaarten if k["soort"] == "mc"]
        if modus == "quiz":
            # zwakke stof eerst, daarna de rest
            mc.sort(key=lambda k: (k["id"] not in aan_de_beurt, doos[k["id"]], random.random()))
            keuze = mc[:aantal]
            random.shuffle(keuze)
            keuze = gemengd(keuze)
        else:
            keuze = gemengd(mc)[: (aantal if modus == "toets" else 200)]
    elif modus == "fouten":
        zwak = [k for k in kaarten if k["id"] in aan_de_beurt and doos[k["id"]] <= 2] or \
               [k for k in kaarten if k["id"] in aan_de_beurt]
        zwak.sort(key=lambda k: (doos[k["id"]], random.random()))
        keuze = zwak[:aantal]
    else:   # kaarten
        keuze = sorted(kaarten, key=lambda k: (k["id"] not in aan_de_beurt, doos[k["id"]], random.random()))[:aantal]
        keuze = gemengd(keuze)
    # De antwoordvolgorde blijft zoals in de vraag: de uitleg verwijst naar de letters ("B is onjuist omdat…").
    return {"vragen": keuze, "beschikbaar": len(kaarten),
            "mc": sum(k["soort"] == "mc" for k in kaarten), "aan_de_beurt": len(aan_de_beurt)}


# ------------------------------------------------------------------ antwoorden, XP en badges

def _xp_voor(score: float, combo: int, modus: str) -> int:
    if score <= 0:
        return 1                                   # meedoen telt ook een beetje
    basis = 10 if modus != "kaarten" else 6
    factor = 2 if combo >= 10 else 1.5 if combo >= 5 else 1
    return round(basis * score * factor)


def _badge(con: sqlite3.Connection, code: str, nieuw: list) -> None:
    if code in BADGES and not con.execute("SELECT 1 FROM oefen_badges WHERE code = ?", (code,)).fetchone():
        con.execute("INSERT INTO oefen_badges (code, tijd) VALUES (?, ?)", (code, db.nu()))
        nieuw.append({"code": code, "naam": BADGES[code][0], "uitleg": BADGES[code][1]})


def reeks(con: sqlite3.Connection) -> int:
    """Aantal dagen op rij (tot en met vandaag, of gisteren als je vandaag nog niet oefende)."""
    dagen = {r[0] for r in con.execute("SELECT DISTINCT dag FROM oefen_log")}
    d = date.today()
    if d.isoformat() not in dagen:
        d -= timedelta(days=1)
    n = 0
    while d.isoformat() in dagen:
        n += 1
        d -= timedelta(days=1)
    return n


def niveau(xp: int) -> dict:
    """Niveau n vraagt in totaal 50·n·(n+1) XP: steeds iets meer per niveau."""
    n = 0
    while 50 * (n + 1) * (n + 2) <= xp:
        n += 1
    onder, boven = 50 * n * (n + 1), 50 * (n + 1) * (n + 2)
    return {"niveau": n + 1, "xp": xp, "in_niveau": xp - onder, "nodig": boven - onder}


def stand(con: sqlite3.Connection) -> dict:
    zorg_voor_schema(con)
    xp = con.execute("SELECT COALESCE(SUM(xp), 0) FROM oefen_log").fetchone()[0]
    vandaag = con.execute("SELECT COUNT(*) FROM oefen_log WHERE dag = ?", (date.today().isoformat(),)).fetchone()[0]
    goed = con.execute("SELECT COUNT(*) FROM oefen_log WHERE score >= 0.8").fetchone()[0]
    badges = [{"code": r["code"], "naam": BADGES[r["code"]][0], "uitleg": BADGES[r["code"]][1], "tijd": r["tijd"]}
              for r in con.execute("SELECT * FROM oefen_badges ORDER BY tijd") if r["code"] in BADGES]
    alle = [{"code": c, "naam": n, "uitleg": u, "behaald": any(b["code"] == c for b in badges)} for c, (n, u) in BADGES.items()]
    # laatste 14 dagen, voor het staafje-overzicht
    dagen = {r["dag"]: r["n"] for r in con.execute(
        "SELECT dag, COUNT(*) n FROM oefen_log WHERE dag >= ? GROUP BY dag",
        ((date.today() - timedelta(days=13)).isoformat(),))}
    historie = [{"dag": (date.today() - timedelta(days=13 - i)).isoformat(),
                 "n": dagen.get((date.today() - timedelta(days=13 - i)).isoformat(), 0)} for i in range(14)]
    return {**niveau(xp), "vandaag": vandaag, "dagdoel": DAGDOEL, "reeks": reeks(con), "goed": goed,
            "badges": alle, "historie": historie}


def antwoord(con: sqlite3.Connection, vraag_id: int, score: float, modus: str, combo: int = 0) -> dict:
    """Legt een antwoord vast: herhaalschema (Leitner), XP, en eventueel nieuwe badges."""
    zorg_voor_schema(con)
    v = con.execute("SELECT * FROM vragen WHERE id = ?", (vraag_id,)).fetchone()
    if not v:
        raise ValueError(f"Vraag {vraag_id} bestaat niet (meer).")
    score = max(0.0, min(1.0, float(score)))
    oude_doos = v["doos"]
    nieuwe_doos = min(5, oude_doos + 1) if score >= 0.8 else 1 if score < 0.5 else oude_doos
    volgende = (date.today() + timedelta(days=INTERVAL_DAGEN[nieuwe_doos])).isoformat()
    con.execute("UPDATE vragen SET doos = ?, volgende_keer = ? WHERE id = ?", (nieuwe_doos, volgende, vraag_id))
    con.execute("INSERT INTO resultaten (vraag_id, score, tijd) VALUES (?,?,?)", (vraag_id, score, db.nu()))
    xp = _xp_voor(score, combo, modus)
    con.execute("INSERT INTO oefen_log (tijd, dag, vraag_id, modus, score, xp) VALUES (?,?,?,?,?,?)",
                (db.nu(), date.today().isoformat(), vraag_id, modus, score, xp))
    nieuw: list = []
    _badge(con, "eerste", nieuw)
    if combo >= 10:
        _badge(con, "combo10", nieuw)
    if combo >= 25:
        _badge(con, "combo25", nieuw)
    if nieuwe_doos == 5 and oude_doos < 5:
        _badge(con, "beheerst", nieuw)
    st = stand(con)
    if st["vandaag"] >= DAGDOEL:
        _badge(con, "dagdoel", nieuw)
    if st["reeks"] >= 3:
        _badge(con, "reeks3", nieuw)
    if st["reeks"] >= 7:
        _badge(con, "reeks7", nieuw)
    if st["goed"] >= 100:
        _badge(con, "honderd", nieuw)
    if st["goed"] >= 500:
        _badge(con, "vijfhonderd", nieuw)
    con.commit()
    oud_niveau = niveau(st["xp"] - xp)["niveau"]
    return {"xp": xp, "doos": nieuwe_doos, "volgende": volgende, "badges": nieuw,
            "stand": stand(con) if nieuw else st, "niveau_omhoog": st["niveau"] > oud_niveau}


def toetscijfer(goed: float, totaal: int, opties: int = 4) -> float:
    """Cijfer met giscorrectie zoals bij de EUR-tentamens: de eerste kwart 'goed' telt als gokken."""
    if totaal <= 0:
        return 1.0
    gok = totaal / opties
    return round(max(1.0, min(10.0, 1 + 9 * (goed - gok) / (totaal - gok))), 1)


def _sleutel(bereik: dict) -> str:
    """Vaste tekstvorm van een bereik, gelijk aan JSON.stringify in de oefenpagina (voor records)."""
    b = {"onderwerp": bereik.get("onderwerp") or "", "vakken": sorted(bereik.get("vakken") or []),
         "weken": sorted(int(w) for w in bereik.get("weken") or [])}
    return json.dumps(b, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def einde(con: sqlite3.Connection, modus: str, bereik: dict, goed: float, totaal: int, seconden: int,
          punten: int = 0, knoop: dict | None = None) -> dict:
    zorg_voor_schema(con)
    cijfer = toetscijfer(goed, totaal) if modus == "toets" else None
    vorig_record = None
    if modus == "snel":
        vorig_record = con.execute("SELECT MAX(punten) FROM oefen_sessies WHERE modus = 'snel' AND bereik = ?",
                                   (_sleutel(bereik),)).fetchone()[0]
    con.execute("""INSERT INTO oefen_sessies (tijd, modus, bereik, goed, totaal, cijfer, punten, seconden)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (db.nu(), modus, _sleutel(bereik), goed, totaal, cijfer, punten, seconden))
    nieuw: list = []
    if modus == "toets" and cijfer is not None and cijfer >= 8 and totaal >= 10:
        _badge(con, "toets8", nieuw)
    if modus == "snel" and goed >= 15:
        _badge(con, "snel15", nieuw)
    alle_vakken = {r[0] for r in con.execute("SELECT naam FROM vakken")}
    if len(alle_vakken) > 1 and (not bereik.get("vakken") or set(bereik["vakken"]) >= alle_vakken):
        _badge(con, "allevakken", nieuw)
    con.commit()
    meester = None
    if knoop and knoop.get("vak") and knoop.get("knoop") and totaal:
        from . import oefenstukken
        n = 1 if modus == "quiz" and totaal >= 5 and goed / totaal >= 0.8 else \
            3 if modus == "toets" and cijfer is not None and cijfer >= 7 and totaal >= 5 else 0
        if n and oefenstukken.niveau_gehaald(con, knoop["vak"], knoop["knoop"], n):
            meester = {"niveau": n, "naam": oefenstukken.NIVEAUS[n - 1]}
    return {"meester": meester, "cijfer": cijfer, "record": modus == "snel" and punten > 0 and (vorig_record is None or punten > vorig_record),
            "vorig_record": vorig_record, "badges": nieuw, "stand": stand(con)}


def overzicht(con: sqlite3.Connection) -> dict:
    """Per vak: weken en onderwerpen met aantallen, wat aan de beurt is en hoe sterk je staat."""
    synchroniseer_samenvattingen(con)
    vandaag = date.today().isoformat()
    vakken = []
    for v in con.execute("SELECT id, naam FROM vakken ORDER BY naam"):
        rijen = con.execute("SELECT week, onderwerp, soort, doos, volgende_keer FROM vragen WHERE vak_id = ?",
                            (v["id"],)).fetchall()
        weken: dict = {}
        onderwerpen: dict = {}
        for r in rijen:
            if r["week"] is not None:
                w = weken.setdefault(r["week"], {"week": r["week"], "n": 0, "mc": 0, "open": 0, "beheerst": 0})
                w["n"] += 1
                w["mc"] += r["soort"] == "mc"
                w["open"] += (not r["volgende_keer"]) or r["volgende_keer"] <= vandaag
                w["beheerst"] += r["doos"] >= 4
            if r["onderwerp"]:
                o = onderwerpen.setdefault(r["onderwerp"], {"onderwerp": r["onderwerp"], "n": 0, "mc": 0})
                o["n"] += 1
                o["mc"] += r["soort"] == "mc"
        vakken.append({
            "naam": v["naam"], "n": len(rijen), "mc": sum(r["soort"] == "mc" for r in rijen),
            "open": sum((not r["volgende_keer"]) or r["volgende_keer"] <= vandaag for r in rijen),
            "beheerst": sum(r["doos"] >= 4 for r in rijen),
            "weken": sorted(weken.values(), key=lambda w: w["week"]),
            "onderwerpen": sorted(onderwerpen.values(), key=lambda o: o["onderwerp"]),
        })
    records = {r["bereik"]: r["p"] for r in con.execute(
        "SELECT bereik, MAX(punten) p FROM oefen_sessies WHERE modus = 'snel' GROUP BY bereik")}
    laatste = [dict(r) for r in con.execute(
        "SELECT tijd, modus, bereik, goed, totaal, cijfer, punten FROM oefen_sessies ORDER BY id DESC LIMIT 8")]
    return {"vakken": vakken, "stand": stand(con), "records": records, "laatste": laatste}

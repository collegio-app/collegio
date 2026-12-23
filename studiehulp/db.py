"""SQLite-opslag. Eén bestand, WAL-modus zodat de watcher kan schrijven terwijl Claude leest."""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS vakken (
    id INTEGER PRIMARY KEY,
    naam TEXT NOT NULL UNIQUE COLLATE NOCASE,
    jargon TEXT NOT NULL DEFAULT '',
    canvas_course_id INTEGER,
    aangemaakt TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bronnen (
    id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    week INTEGER NOT NULL DEFAULT 0,
    soort TEXT NOT NULL CHECK (soort IN ('audio', 'slides')),
    code TEXT NOT NULL,
    titel TEXT NOT NULL,
    pad TEXT NOT NULL,
    hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'wacht',   -- wacht | bezig | klaar | fout
    fout TEXT,
    duur REAL,
    toegevoegd TEXT NOT NULL,
    verwerkt TEXT,
    UNIQUE (vak_id, code),
    UNIQUE (vak_id, hash)
);

CREATE TABLE IF NOT EXISTS segmenten (
    id INTEGER PRIMARY KEY,
    bron_id INTEGER NOT NULL REFERENCES bronnen(id) ON DELETE CASCADE,
    start REAL NOT NULL,
    eind REAL NOT NULL,
    tekst TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_segmenten_bron ON segmenten(bron_id, start);

CREATE TABLE IF NOT EXISTS slides (
    id INTEGER PRIMARY KEY,
    bron_id INTEGER NOT NULL REFERENCES bronnen(id) ON DELETE CASCADE,
    nr INTEGER NOT NULL,
    tekst TEXT NOT NULL,
    notities TEXT NOT NULL DEFAULT '',
    UNIQUE (bron_id, nr)
);

-- Welk stuk transcript hoort bij welke slide (automatisch bepaald).
CREATE TABLE IF NOT EXISTS koppelingen (
    segment_id INTEGER PRIMARY KEY REFERENCES segmenten(id) ON DELETE CASCADE,
    slide_id INTEGER NOT NULL REFERENCES slides(id) ON DELETE CASCADE,
    score REAL NOT NULL
);

-- Handmatige correcties uit de transcriptviewer: "op dit moment hoort deze slide".
CREATE TABLE IF NOT EXISTS slide_ankers (
    segment_id INTEGER PRIMARY KEY REFERENCES segmenten(id) ON DELETE CASCADE,
    slide_id INTEGER NOT NULL REFERENCES slides(id) ON DELETE CASCADE,
    gemaakt TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    sleutel TEXT PRIMARY KEY,
    waarde TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS zoekindex USING fts5(
    tekst, soort UNINDEXED, ref_id UNINDEXED, vak_id UNINDEXED,
    tokenize = 'unicode61 remove_diacritics 2'
);

CREATE TABLE IF NOT EXISTS onderwerpen (
    id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    naam TEXT NOT NULL,
    beschrijving TEXT NOT NULL DEFAULT '',
    weken TEXT NOT NULL DEFAULT '',
    UNIQUE (vak_id, naam)
);

CREATE TABLE IF NOT EXISTS samenvattingen (
    id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    niveau TEXT NOT NULL CHECK (niveau IN ('week', 'onderwerp', 'totaal')),
    sleutel TEXT NOT NULL,
    versie INTEGER NOT NULL,
    inhoud TEXT NOT NULL,
    aangemaakt TEXT NOT NULL,
    UNIQUE (vak_id, niveau, sleutel, versie)
);

CREATE TABLE IF NOT EXISTS vragen (
    id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    week INTEGER,
    onderwerp TEXT,
    soort TEXT NOT NULL DEFAULT 'open',      -- open | mc | casus
    vraag TEXT NOT NULL,
    opties TEXT NOT NULL DEFAULT '',
    antwoord TEXT NOT NULL,
    toelichting TEXT NOT NULL DEFAULT '',
    bronnen TEXT NOT NULL DEFAULT '',
    doos INTEGER NOT NULL DEFAULT 1,         -- Leitner-systeem: 1 = vaak herhalen, 5 = beheerst
    volgende_keer TEXT,
    aangemaakt TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS resultaten (
    id INTEGER PRIMARY KEY,
    vraag_id INTEGER NOT NULL REFERENCES vragen(id) ON DELETE CASCADE,
    score REAL NOT NULL,
    tijd TEXT NOT NULL
);

-- Oefentoetsen / oude tentamens (los van de lesweken). Verwijzing: [T1 p3]
CREATE TABLE IF NOT EXISTS toetsen (
    id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    titel TEXT NOT NULL,
    pad TEXT NOT NULL,
    hash TEXT NOT NULL,
    toegevoegd TEXT NOT NULL,
    UNIQUE (vak_id, code),
    UNIQUE (vak_id, hash)
);
CREATE TABLE IF NOT EXISTS toets_paginas (
    id INTEGER PRIMARY KEY,
    toets_id INTEGER NOT NULL REFERENCES toetsen(id) ON DELETE CASCADE,
    nr INTEGER NOT NULL,
    tekst TEXT NOT NULL,
    UNIQUE (toets_id, nr)
);

-- Markeringen en opmerkingen in samenvattingen (lezer). Het citaat met wat tekst ervoor en erna
-- maakt het mogelijk de markering terug te vinden, ook in een nieuwere versie van de samenvatting.
CREATE TABLE IF NOT EXISTS annotaties (
    id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    niveau TEXT NOT NULL,
    sleutel TEXT NOT NULL,
    versie INTEGER NOT NULL,
    kleur TEXT NOT NULL DEFAULT 'geel',     -- geel | groen | blauw | roze | notitie
    citaat TEXT NOT NULL,
    voor TEXT NOT NULL DEFAULT '',
    na TEXT NOT NULL DEFAULT '',
    positie INTEGER NOT NULL DEFAULT 0,
    opmerking TEXT NOT NULL DEFAULT '',
    aangemaakt TEXT NOT NULL,
    gewijzigd TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_annotaties ON annotaties(vak_id, niveau, sleutel);

-- Schrijfstijl voor samenvattingen. vak_id 0 = standaard voor alle vakken.
CREATE TABLE IF NOT EXISTS schrijfstijl (
    vak_id INTEGER PRIMARY KEY,
    instellingen TEXT NOT NULL,
    gewijzigd TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS panopto_sessies (
    sessie_id TEXT PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    titel TEXT NOT NULL,
    gedownload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS canvas_bestanden (
    canvas_id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    naam TEXT NOT NULL,
    gedownload TEXT NOT NULL
);
"""


def nu() -> str:
    return datetime.now().isoformat(timespec="seconds")


def verbind(db_pad: Path) -> sqlite3.Connection:
    # Ruime wachttijd: als een ander onderdeel net schrijft, wacht deze verbinding tot 2 minuten
    # in plaats van meteen 'database is locked' te melden.
    con = sqlite3.connect(db_pad, timeout=120)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=120000")
    con.executescript(SCHEMA)
    _migreer(con)
    return con


def _migreer(con: sqlite3.Connection) -> None:
    """Kolommen die in latere versies zijn bijgekomen toevoegen aan een bestaande database."""
    kolommen = {r[1] for r in con.execute("PRAGMA table_info(vakken)")}
    for naam, type_ in (("panopto_url", "TEXT"), ("week1_start", "TEXT"), ("actief", "INTEGER NOT NULL DEFAULT 1")):
        if naam not in kolommen:
            con.execute(f"ALTER TABLE vakken ADD COLUMN {naam} {type_}")
    # Vaknamen die geen veilige mapnaam zijn (zoals '..') uit oudere versies krijgen een neutrale naam.
    from .veilig import mapnaam
    for r in con.execute("SELECT id, naam FROM vakken").fetchall():
        try:
            mapnaam(r[1])
        except ValueError:
            con.execute("UPDATE vakken SET naam = ? WHERE id = ?", (f"Vak {r[0]}", r[0]))
    con.commit()


# ---------- tijd ----------

def fmt_tijd(sec: float) -> str:
    sec = int(round(sec))
    u, rest = divmod(sec, 3600)
    m, s = divmod(rest, 60)
    return f"{u}:{m:02d}:{s:02d}" if u else f"{m}:{s:02d}"


def parse_tijd(t: str) -> float:
    delen = [float(x) for x in t.strip().split(":")]
    sec = 0.0
    for d in delen:
        sec = sec * 60 + d
    return sec


# ---------- vakken ----------

def vind_vak(con: sqlite3.Connection, naam: str) -> sqlite3.Row | None:
    r = con.execute("SELECT * FROM vakken WHERE naam = ?", (naam,)).fetchone()
    if r:
        return r
    # Ook gedeeltelijke naam accepteren als die eenduidig is ("Verbintenissen" -> "Verbintenissenrecht").
    rijen = con.execute("SELECT * FROM vakken WHERE naam LIKE ?", (f"%{naam}%",)).fetchall()
    return rijen[0] if len(rijen) == 1 else None


def vak_of_fout(con: sqlite3.Connection, naam: str) -> sqlite3.Row:
    v = vind_vak(con, naam)
    if v is None:
        namen = ", ".join(r["naam"] for r in con.execute("SELECT naam FROM vakken ORDER BY naam"))
        raise ValueError(f"Vak '{naam}' niet gevonden (of niet eenduidig). Bestaande vakken: {namen or 'geen'}")
    return v


def maak_vak(con: sqlite3.Connection, naam: str, jargon: str = "") -> sqlite3.Row:
    from .veilig import mapnaam
    naam = mapnaam(naam)            # de naam wordt ook een map: geen '..', scheidingstekens of Windows-apparaatnamen
    bestaand = con.execute("SELECT * FROM vakken WHERE naam = ?", (naam,)).fetchone()
    if bestaand:
        return bestaand
    con.execute("INSERT INTO vakken (naam, jargon, aangemaakt) VALUES (?, ?, ?)", (naam, jargon, nu()))
    con.commit()
    return con.execute("SELECT * FROM vakken WHERE naam = ?", (naam,)).fetchone()


# ---------- bronnen ----------

def nieuwe_code(con: sqlite3.Connection, vak_id: int, week: int, soort: str) -> str:
    letter = "A" if soort == "audio" else "S"
    prefix = f"W{week}-{letter}"
    codes = [r["code"] for r in con.execute(
        "SELECT code FROM bronnen WHERE vak_id = ? AND code LIKE ?", (vak_id, prefix + "%"))]
    nummers = [int(c[len(prefix):]) for c in codes if c[len(prefix):].isdigit()]
    return f"{prefix}{max(nummers, default=0) + 1}"


CODE_PATROON = r"(?:W\d+-[AS]\d+|T\d+)"

VERWIJZING_RE = re.compile(
    r"\[?\s*(W\d+-[AS]\d+|T\d+)\s*(?:@\s*)?(?:(\d{1,2}:\d{2}(?::\d{2})?)|(?:pagina|pag|p|slide|dia)\.?\s*(\d+))?\s*\]?",
    re.IGNORECASE,
)


def parse_verwijzing(tekst: str) -> tuple[str, float | None, int | None]:
    """'W3-A1 47:12' -> ('W3-A1', 2832.0, None); 'W3-S1 p14' -> ('W3-S1', None, 14)."""
    m = VERWIJZING_RE.search(tekst)
    if not m:
        raise ValueError(f"Kan verwijzing '{tekst}' niet lezen. Verwacht bijv. 'W3-A1 47:12', 'W3-S1 p14' of 'T1 p3'.")
    code = m.group(1).upper()
    tijd = parse_tijd(m.group(2)) if m.group(2) else None
    slide = int(m.group(3)) if m.group(3) else None
    return code, tijd, slide


def indexeer(con: sqlite3.Connection, tekst: str, soort: str, ref_id: int, vak_id: int) -> None:
    con.execute("INSERT INTO zoekindex (tekst, soort, ref_id, vak_id) VALUES (?, ?, ?, ?)",
                (tekst, soort, ref_id, vak_id))


def wis_inhoud_bron(con: sqlite3.Connection, bron_id: int) -> None:
    """Verwijdert transcript/slides van een bron (voor opnieuw verwerken)."""
    seg_ids = [r[0] for r in con.execute("SELECT id FROM segmenten WHERE bron_id = ?", (bron_id,))]
    slide_ids = [r[0] for r in con.execute("SELECT id FROM slides WHERE bron_id = ?", (bron_id,))]
    for soort, ids in (("segment", seg_ids), ("slide", slide_ids)):
        for i in range(0, len(ids), 500):
            deel = ids[i:i + 500]
            con.execute(
                f"DELETE FROM zoekindex WHERE soort = ? AND ref_id IN ({','.join('?' * len(deel))})",
                (soort, *deel))
    con.execute("DELETE FROM segmenten WHERE bron_id = ?", (bron_id,))
    con.execute("DELETE FROM slides WHERE bron_id = ?", (bron_id,))

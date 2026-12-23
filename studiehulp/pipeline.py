"""Inbox verwerken: bestanden registreren, transcriberen, slides uitlezen en koppelen."""

from __future__ import annotations

import hashlib
import re
import shutil
import sqlite3
import sys
import time
from pathlib import Path
from typing import Callable

from . import db
from .veilig import onder
from .align import lijn_uit, maak_blokken
from .config import AUDIO_EXT, SLIDE_EXT, STANDAARD_JARGON, TOETS_EXT, TOETS_MAP, Config
from .slides import lees_slides
from . import ocr

WEEK_RE = re.compile(r"(?:^|[^a-z])(?:week|wk|w)[\s_-]*0*(\d{1,2})(?!\d)", re.IGNORECASE)
TOETS_RE = re.compile(r"toets|tentamen|exam|hertentamen|proefexamen", re.IGNORECASE)
NEGEER = (".crdownload", ".part", ".tmp", ".download")

Log = Callable[[str], None]
Voortgang = Callable[[str, float], None]


def bepaal_week(relatief: Path) -> int:
    """Week uit mapnaam ('Week 3', 'wk03', 'W3') of anders uit de bestandsnaam. 0 = onbekend."""
    for deel in [*relatief.parts[:-1], relatief.stem]:
        m = WEEK_RE.search(deel)
        if m:
            return int(m.group(1))
    return 0


def bestand_hash(pad: Path) -> str:
    h = hashlib.sha256()
    with open(pad, "rb") as f:
        for blok in iter(lambda: f.read(1 << 20), b""):
            h.update(blok)
    return h.hexdigest()


def _vrij_pad(doel: Path) -> Path:
    if not doel.exists():
        return doel
    for i in range(2, 1000):
        kandidaat = doel.with_name(f"{doel.stem} ({i}){doel.suffix}")
        if not kandidaat.exists():
            return kandidaat
    raise RuntimeError(f"Geen vrije bestandsnaam voor {doel}")


def scan_inbox(cfg: Config, con: sqlite3.Connection, log: Log = print) -> int:
    """Registreert nieuwe bestanden uit inbox/<Vak>/... en verplaatst ze naar bestanden/."""
    nieuw = 0
    for vak_map in sorted(p for p in cfg.inbox.iterdir() if p.is_dir()):
        for pad in sorted(vak_map.rglob("*")):
            if not pad.is_file() or pad.name.startswith(("~$", ".")) or pad.suffix.lower() in NEGEER:
                continue
            ext = pad.suffix.lower()
            relatief = pad.relative_to(vak_map)
            is_toets = ext in TOETS_EXT and (
                any(TOETS_RE.search(d) for d in relatief.parts[:-1])
                or (ext in {".pdf", ".docx"} and TOETS_RE.search(pad.stem) is not None))
            if is_toets:
                if time.time() - pad.stat().st_mtime >= 10:
                    vak = db.maak_vak(con, vak_map.name, STANDAARD_JARGON)
                    if registreer_toets(cfg, con, vak, pad, log):
                        nieuw += 1
                continue
            if ext not in AUDIO_EXT | SLIDE_EXT:
                if ext == ".ppt":
                    log(f"Overgeslagen: {pad.name} is een oud .ppt-bestand. Sla het op als .pptx of PDF.")
                continue
            if time.time() - pad.stat().st_mtime < 10:
                continue  # wordt waarschijnlijk nog gekopieerd of gedownload
            vak = db.maak_vak(con, vak_map.name, STANDAARD_JARGON)
            week = bepaal_week(relatief)
            soort = "audio" if ext in AUDIO_EXT else "slides"
            h = bestand_hash(pad)
            dubbel = con.execute("SELECT code FROM bronnen WHERE vak_id = ? AND hash = ?", (vak["id"], h)).fetchone()
            if dubbel:
                doel = _vrij_pad(onder(cfg.bestanden, vak["naam"], "_dubbel", pad.name))
                doel.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(pad), doel)
                log(f"{pad.name} staat er al in als {dubbel['code']}; verplaatst naar _dubbel.")
                continue
            doel = _vrij_pad(onder(cfg.bestanden, vak["naam"], f"Week {week}" if week else "Week onbekend", pad.name))
            doel.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(pad), doel)
            code = db.nieuwe_code(con, vak["id"], week, soort)
            con.execute(
                "INSERT INTO bronnen (vak_id, week, soort, code, titel, pad, hash, toegevoegd) VALUES (?,?,?,?,?,?,?,?)",
                (vak["id"], week, soort, code, pad.name, str(doel), h, db.nu()))
            con.commit()
            log(f"Nieuw: {vak['naam']} / week {week or '?'} / {pad.name} -> {code}")
            ander = vermoedelijk_ander_vak(con, con.execute(
                "SELECT id FROM bronnen WHERE vak_id = ? AND code = ?", (vak["id"], code)).fetchone()["id"])
            if ander:
                log(f"  Let op: {pad.name} lijkt bij {ander} te horen (vakcode in de naam). "
                    f"Verplaats hem zo nodig via Vakken → ⋯ → Ander vak.")
            nieuw += 1
        # Lege weekmappen opruimen, de vakmap zelf laten staan.
        for sub in sorted((p for p in vak_map.rglob("*") if p.is_dir()), reverse=True):
            try:
                sub.rmdir()
            except OSError:
                pass
    return nieuw


def registreer_toets(cfg: Config, con: sqlite3.Connection, vak: sqlite3.Row, pad: Path, log: Log = print) -> bool:
    """Oefentoets/oud tentamen: tekst per pagina uitlezen en doorzoekbaar maken. Snel, dus meteen."""
    h = bestand_hash(pad)
    dubbel = con.execute("SELECT code FROM toetsen WHERE vak_id = ? AND hash = ?", (vak["id"], h)).fetchone()
    doel = _vrij_pad(onder(cfg.bestanden, vak["naam"], "_dubbel" if dubbel else TOETS_MAP, pad.name))
    doel.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(pad), doel)
    if dubbel:
        log(f"{pad.name} staat er al in als {dubbel['code']}; verplaatst naar _dubbel.")
        return False
    nrs = [int(r["code"][1:]) for r in con.execute("SELECT code FROM toetsen WHERE vak_id = ?", (vak["id"],))]
    code = f"T{max(nrs, default=0) + 1}"
    cur = con.execute("INSERT INTO toetsen (vak_id, code, titel, pad, hash, toegevoegd) VALUES (?,?,?,?,?,?)",
                      (vak["id"], code, pad.name, str(doel), h, db.nu()))
    try:
        paginas = lees_slides(doel)
    except Exception as e:
        paginas = []
        log(f"Kon tekst uit {pad.name} niet lezen: {e}")
    paginas, _ = ocr.vul_aan(doel, paginas, cfg, log)
    leeg = 0
    for nr, tekst, notities in paginas:
        volledig = (tekst + "\n" + notities).strip()
        pc = con.execute("INSERT INTO toets_paginas (toets_id, nr, tekst) VALUES (?,?,?)", (cur.lastrowid, nr, volledig))
        if volledig:
            db.indexeer(con, volledig, "toets", pc.lastrowid, vak["id"])
        else:
            leeg += 1
    con.commit()
    log(f"Oefentoets: {vak['naam']} / {pad.name} -> {code} ({len(paginas)} pagina's)")
    if paginas and leeg == len(paginas):
        log(f"  Let op: {code} bevat geen leesbare tekst en tekstherkenning lukte (nog) niet. "
            "Bij de volgende verwerking wordt het opnieuw geprobeerd.")
    return True


def verwerk_slides(con: sqlite3.Connection, bron: sqlite3.Row, cfg: Config | None = None,
                   log: Log = print) -> None:
    db.wis_inhoud_bron(con, bron["id"])
    pad = Path(bron["pad"])
    paginas, _ = ocr.vul_aan(pad, lees_slides(pad), cfg, log)
    for nr, tekst, notities in paginas:
        cur = con.execute("INSERT INTO slides (bron_id, nr, tekst, notities) VALUES (?,?,?,?)",
                          (bron["id"], nr, tekst, notities))
        volledig = (tekst + "\n" + notities).strip()
        if volledig:
            db.indexeer(con, volledig, "slide", cur.lastrowid, bron["vak_id"])


def verwerk_audio(cfg: Config, con: sqlite3.Connection, bron: sqlite3.Row, log: Log = print,
                  voortgang: Voortgang | None = None) -> float:
    from .transcribe import transcribeer

    vak = con.execute("SELECT * FROM vakken WHERE id = ?", (bron["vak_id"],)).fetchone()
    db.wis_inhoud_bron(con, bron["id"])
    con.commit()
    duur, segmenten = transcribeer(Path(bron["pad"]), cfg, jargon=vak["jargon"], log=log)
    log(f"Transcriberen {bron['code']} ({db.fmt_tijd(duur)} audio)...")
    t0, vorige_melding = time.time(), -10.0
    buffer: list[tuple[float, float, str]] = []

    def schrijf() -> None:
        # Segmenten eerst verzamelen en dan in één korte transactie wegschrijven. Zo houdt het
        # (trage) transcriberen de database niet op slot voor de rest van de app ('database is locked').
        if not buffer:
            return
        for start_, eind_, tekst_ in buffer:
            cur = con.execute("INSERT INTO segmenten (bron_id, start, eind, tekst) VALUES (?,?,?,?)",
                              (bron["id"], start_, eind_, tekst_))
            db.indexeer(con, tekst_, "segment", cur.lastrowid, bron["vak_id"])
        con.commit()
        buffer.clear()

    for start, eind, tekst in segmenten:
        buffer.append((start, eind, tekst))
        if len(buffer) >= 25:
            schrijf()
        pct = 100 * eind / duur if duur else 0
        if voortgang:
            voortgang(bron["code"], pct)
        if pct - vorige_melding >= 10:
            vorige_melding = pct
            log(f"  {bron['code']}: {pct:.0f}% ({db.fmt_tijd(eind)} van {db.fmt_tijd(duur)}, {time.time() - t0:.0f} s bezig)")
    schrijf()
    log(f"  {bron['code']} klaar in {time.time() - t0:.0f} s.")
    return duur


# Decks die geen collegeslides zijn (opdrachten, antwoorden, syllabus...). Die vervuilen de koppeling.
NIET_COLLEGE = re.compile(
    r"opdracht|werkcollege|oefenvra|oefencasus|modelantwoord|responsie|syllabus|antwoord|topic.?tree|"
    r"weekschema|jurisprudentiebundel|tutorial|werkgroep|^canvas - |studiebron|^literatuur - ", re.I)
LITERATUUR = re.compile(r"^literatuur - |/literatuur/", re.I)
KOPPEL_VERSIE = "3"   # 3: kennisclips niet meer aan hoorcollegeslides


WEBCAST = re.compile(r"web.?cast|kennisclip", re.I)


def _college_decks(con: sqlite3.Connection, vak_id: int, week: int, audio_titel: str = "") -> list[sqlite3.Row]:
    """Kiest de decks die bij deze opname horen: geen opdrachten/antwoorden; bij een webcast alleen de webcastslides.

    (Webcastslides bij een gewoon college uitsluiten maakte de koppeling op de echte data juist slechter:
    docenten grijpen er in het college op terug.)"""
    decks = con.execute(
        "SELECT id, code, titel, pad FROM bronnen WHERE vak_id = ? AND week = ? AND soort = 'slides' AND status = 'klaar' ORDER BY code",
        (vak_id, week)).fetchall()
    naam = lambda d: f"{d['titel']} {Path(d['pad'] or '').name}"
    college = [d for d in decks if not NIET_COLLEGE.search(naam(d))] or \
        [d for d in decks if not LITERATUUR.search(d["titel"])]   # artikelen horen nooit bij een opname
    if WEBCAST.search(audio_titel or ""):
        # Kennisclip/webcast: alleen eigen webcastslides, nooit de slides van het hoorcollege.
        # Zijn er meerdere webcastdecks, dan het deck waarvan de naam het meest op de clip lijkt.
        eigen = [d for d in decks if WEBCAST.search(naam(d))]
        if len(eigen) <= 1:
            return eigen
        woorden = lambda t: {w for w in re.findall(r"[a-zà-ÿ]{4,}", t.lower())} - {"webcast", "kennisclip", "pptx"}
        clip = woorden(audio_titel)
        score = {d["id"]: len(clip & woorden(naam(d))) for d in eigen}
        beste = max(score.values())
        return [d for d in eigen if score[d["id"]] == beste] if beste else []
    return college


def koppel_week(cfg: Config, con: sqlite3.Connection, vak_id: int, week: int) -> int:
    """Koppelt elk klaar transcript in deze week aan de collegeslides van deze week (incl. handmatige ankers)."""
    audio = con.execute(
        "SELECT id, titel FROM bronnen WHERE vak_id = ? AND week = ? AND soort = 'audio' AND status = 'klaar'",
        (vak_id, week)).fetchall()
    aantal = 0
    for a in audio:
        segs = [(r["id"], r["start"], r["eind"], r["tekst"]) for r in con.execute(
            "SELECT id, start, eind, tekst FROM segmenten WHERE bron_id = ? ORDER BY start", (a["id"],))]
        ankers = {r["segment_id"]: r["slide_id"] for r in con.execute(
            "SELECT k.segment_id, k.slide_id FROM slide_ankers k JOIN segmenten g ON g.id = k.segment_id WHERE g.bron_id = ?",
            (a["id"],))}
        # Een anker naar een deck dat we hadden weggefilterd: dat deck toch meenemen.
        bron_ids = [d["id"] for d in _college_decks(con, vak_id, week, a["titel"])]
        if ankers:
            for (bid,) in con.execute(
                    f"SELECT DISTINCT bron_id FROM slides WHERE id IN ({','.join('?' * len(ankers))})", tuple(ankers.values())):
                if bid not in bron_ids:
                    bron_ids.append(bid)
        slide_rijen = [r for bid in bron_ids for r in con.execute(
            "SELECT id, tekst || ' ' || notities AS t FROM slides WHERE bron_id = ? ORDER BY nr", (bid,))]
        con.execute("DELETE FROM koppelingen WHERE segment_id IN (SELECT id FROM segmenten WHERE bron_id = ?)", (a["id"],))
        if not slide_rijen or not segs:
            continue
        blokken = maak_blokken(segs)
        index = {r["id"]: i for i, r in enumerate(slide_rijen)}
        # Een anker geldt voor het blok waarin het staat; het blok wordt daar ook gesplitst,
        # zodat het anker precies vanaf dat segment ingaat.
        if ankers:
            gesplitst = []
            tekst_van = {sid: t for sid, _, _, t in segs}
            for ids, _ in blokken:
                huidig: list[int] = []
                for sid in ids:
                    if sid in ankers and huidig:
                        gesplitst.append(huidig)
                        huidig = []
                    huidig.append(sid)
                gesplitst.append(huidig)
            blokken = [(ids, " ".join(tekst_van[s] for s in ids)) for ids in gesplitst]
        vast = {i: index[ankers[ids[0]]] for i, (ids, _) in enumerate(blokken) if ids[0] in ankers and ankers[ids[0]] in index}
        route = lijn_uit([t for _, t in blokken], [r["t"] for r in slide_rijen], vast=vast)
        rijen = [(sid, slide_rijen[idx]["id"], 1.0 if i in vast else sc)
                 for i, ((ids, _), (idx, sc)) in enumerate(zip(blokken, route)) for sid in ids]
        con.executemany("INSERT OR REPLACE INTO koppelingen (segment_id, slide_id, score) VALUES (?,?,?)", rijen)
        aantal += 1
    con.commit()
    return aantal


def herkoppel_alles(cfg: Config, con: sqlite3.Connection, forceer: bool = False) -> int:
    """Koppelt alle weken opnieuw als de koppelmethode verbeterd is (of als forceer)."""
    r = con.execute("SELECT waarde FROM meta WHERE sleutel = 'koppel_versie'").fetchone()
    if r and r[0] == KOPPEL_VERSIE and not forceer:
        return 0
    weken = con.execute("SELECT DISTINCT vak_id, week FROM bronnen WHERE soort = 'audio' AND status = 'klaar'").fetchall()
    n = sum(koppel_week(cfg, con, w["vak_id"], w["week"]) for w in weken)
    con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('koppel_versie', ?)", (KOPPEL_VERSIE,))
    con.commit()
    return n


def herken_lege_pdfs(cfg: Config, con: sqlite3.Connection, log: Log = print) -> int:
    """Oefentoetsen en slides die eerder zonder tekst zijn ingelezen (scans, ANS-inzage):
    alsnog tekstherkenning. Pagina's die al tekst hebben blijven ongemoeid."""
    aantal = 0
    for t in con.execute("SELECT * FROM toetsen WHERE pad LIKE '%.pdf'").fetchall():
        leeg = {r["nr"]: r["id"] for r in con.execute(
            "SELECT id, nr FROM toets_paginas WHERE toets_id = ? AND trim(tekst) = ''", (t["id"],))}
        sleutel = f"ocr_klaar_toets_{t['id']}"
        if not leeg or not Path(t["pad"]).exists() or \
                con.execute("SELECT 1 FROM meta WHERE sleutel = ?", (sleutel,)).fetchone():
            continue
        herkend = ocr.herken_pdf(Path(t["pad"]), cfg, set(leeg), log)
        if not herkend and not ocr.tessdata(cfg, lambda *_: None):
            break   # geen taalmodel: later opnieuw proberen
        for nr, tekst in herkend.items():
            con.execute("UPDATE toets_paginas SET tekst = ? WHERE id = ?", (tekst, leeg[nr]))
            db.indexeer(con, tekst, "toets", leeg[nr], t["vak_id"])
        con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES (?, ?)", (sleutel, db.nu()))
        con.commit()
        if herkend:
            log(f"Tekstherkenning: {t['code']} ({t['titel']}): {len(herkend)} pagina('s) gelezen.")
            aantal += 1
    # Slides die volledig leeg zijn: opnieuw in de wachtrij; verwerk_slides doet dan OCR.
    for b in con.execute("""SELECT b.* FROM bronnen b WHERE b.soort = 'slides' AND b.status = 'klaar'
                            AND b.pad LIKE '%.pdf'
                            AND NOT EXISTS (SELECT 1 FROM slides s WHERE s.bron_id = b.id AND trim(s.tekst) != '')""").fetchall():
        sleutel = f"ocr_klaar_bron_{b['id']}"
        if not Path(b["pad"]).exists() or con.execute("SELECT 1 FROM meta WHERE sleutel = ?", (sleutel,)).fetchone():
            continue
        if not ocr.tessdata(cfg, log):
            break
        con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES (?, ?)", (sleutel, db.nu()))
        con.execute("UPDATE bronnen SET status = 'wacht' WHERE id = ?", (b["id"],))
        con.commit()
        log(f"Slides {b['code']} bevatten geen tekst; opnieuw inlezen met tekstherkenning.")
        aantal += 1
    return aantal


def verwerk_wachtrij(cfg: Config, con: sqlite3.Connection, log: Log = print,
                     voortgang: Voortgang | None = None, klaar: Callable[[dict], None] | None = None) -> int:
    # Na een crash of afgebroken run: 'bezig' opnieuw in de wachtrij.
    con.execute("UPDATE bronnen SET status = 'wacht' WHERE status = 'bezig'")
    con.commit()
    aantal = 0
    # Slides eerst (snel), dan audio (traag), zodat koppelen direct kan.
    wachtrij = con.execute(
        "SELECT * FROM bronnen WHERE status = 'wacht' ORDER BY soort = 'audio', toegevoegd").fetchall()
    for bron in wachtrij:
        con.execute("UPDATE bronnen SET status = 'bezig', fout = NULL WHERE id = ?", (bron["id"],))
        con.commit()
        try:
            duur = None
            if bron["soort"] == "slides":
                verwerk_slides(con, bron, cfg, log)
                log(f"Slides uitgelezen: {bron['code']} ({bron['titel']})")
            else:
                if voortgang:
                    voortgang(bron["code"], 0.0)
                duur = verwerk_audio(cfg, con, bron, log, voortgang)
            con.execute("UPDATE bronnen SET status = 'klaar', duur = ?, verwerkt = ? WHERE id = ?",
                        (duur, db.nu(), bron["id"]))
            con.commit()
            koppel_week(cfg, con, bron["vak_id"], bron["week"])
            aantal += 1
            if klaar:
                try:
                    klaar(dict(bron))
                except Exception:
                    pass
        except Exception as e:
            con.rollback()
            con.execute("UPDATE bronnen SET status = 'fout', fout = ? WHERE id = ?", (f"{type(e).__name__}: {e}", bron["id"]))
            con.commit()
            log(f"FOUT bij {bron['code']} ({bron['titel']}): {e}")
    return aantal


class _Slot:
    """Zorgt dat er maar één verwerker tegelijk draait (app, watcher of bat-bestand)."""

    def __init__(self, pad: Path):
        self.pad, self.f = pad, None

    def __enter__(self) -> bool:
        self.f = open(self.pad, "a+")
        try:
            if sys.platform == "win32":
                import msvcrt
                self.f.seek(0)
                msvcrt.locking(self.f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.f.close()
            self.f = None
            return False

    def __exit__(self, *exc) -> None:
        if self.f:
            try:
                if sys.platform == "win32":
                    import msvcrt
                    self.f.seek(0)
                    msvcrt.locking(self.f.fileno(), msvcrt.LK_UNLCK, 1)
            finally:
                self.f.close()


def verwerk_alles(cfg: Config, log: Log = print, voortgang: Voortgang | None = None,
                  klaar: Callable[[dict], None] | None = None) -> int:
    with _Slot(cfg.basis / ".verwerken.lock") as gekregen:
        if not gekregen:
            log("Er draait al een verwerking (bijv. in de Studiehulp-app); deze wacht.")
            return 0
        con = db.verbind(cfg.db_pad)
        try:
            scan_inbox(cfg, con, log)
            try:
                herken_lege_pdfs(cfg, con, log)
            except Exception as e:
                log(f"Tekstherkenning mislukt: {e}")
            try:
                n = herkoppel_alles(cfg, con)
                if n:
                    log(f"Slides opnieuw gekoppeld aan {n} opname(s) met de verbeterde methode.")
            except Exception as e:
                log(f"Opnieuw koppelen mislukt: {e}")
            return verwerk_wachtrij(cfg, con, log, voortgang, klaar)
        finally:
            con.close()


def blijf_kijken(cfg: Config, interval: int = 30, log: Log = print) -> None:
    log(f"Studiehulp kijkt in {cfg.inbox} (elke {interval} s). Stoppen met Ctrl+C.")
    while True:
        try:
            verwerk_alles(cfg, log)
        except Exception as e:
            log(f"Fout tijdens verwerken: {e}")
        time.sleep(interval)


VAKCODE_RE = re.compile(r"\b([A-Z]{2,4}\d{3})\b")


def vermoedelijk_ander_vak(con: sqlite3.Connection, bron_id: int) -> str | None:
    """Als de bestandsnaam een vakcode bevat (bijv. 'RD113') die alleen bij een ánder vak voorkomt,
    geef de naam van dat vak terug. Anders None."""
    b = con.execute("SELECT * FROM bronnen WHERE id = ?", (bron_id,)).fetchone()
    if not b:
        return None
    codes = set(VAKCODE_RE.findall(b["titel"]))
    if not codes:
        return None
    per_vak: dict[int, set[str]] = {}
    for r in con.execute("SELECT vak_id, titel FROM bronnen WHERE id != ?", (bron_id,)):
        per_vak.setdefault(r["vak_id"], set()).update(VAKCODE_RE.findall(r["titel"]))
    eigen = per_vak.get(b["vak_id"], set())
    if not eigen or codes & eigen:
        # Eigen vak heeft (nog) geen vakcode, of dezelfde: geen reden om te twijfelen.
        return None
    for vak_id, vak_codes in per_vak.items():
        if vak_id != b["vak_id"] and codes & vak_codes:
            return con.execute("SELECT naam FROM vakken WHERE id = ?", (vak_id,)).fetchone()["naam"]
    return None


def verplaats_bron(cfg: Config, con: sqlite3.Connection, bron_id: int, vak_naam: str | None, week: int) -> str:
    """Verplaatst een bron naar een ander vak en/of andere week. Het transcript blijft behouden.
    Geeft de nieuwe code terug."""
    b = con.execute("SELECT * FROM bronnen WHERE id = ?", (bron_id,)).fetchone()
    if not b:
        raise ValueError("Bron niet gevonden.")
    doelvak = db.vak_of_fout(con, vak_naam) if vak_naam else con.execute(
        "SELECT * FROM vakken WHERE id = ?", (b["vak_id"],)).fetchone()
    if doelvak["id"] == b["vak_id"] and week == b["week"]:
        return b["code"]
    if doelvak["id"] != b["vak_id"] and con.execute(
            "SELECT 1 FROM bronnen WHERE vak_id = ? AND hash = ?", (doelvak["id"], b["hash"])).fetchone():
        raise ValueError(f"Dit bestand staat al bij {doelvak['naam']}.")
    code = db.nieuwe_code(con, doelvak["id"], week, b["soort"])
    oud_pad = Path(b["pad"])
    nieuw_pad = _vrij_pad(cfg.bestanden / doelvak["naam"] / (f"Week {week}" if week else "Week onbekend") / oud_pad.name)
    try:
        if oud_pad.exists():
            nieuw_pad.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(oud_pad), nieuw_pad)
        else:
            nieuw_pad = oud_pad
    except OSError:
        nieuw_pad = oud_pad  # bestand in gebruik: alleen de administratie aanpassen
    con.execute("UPDATE bronnen SET vak_id = ?, week = ?, code = ?, pad = ? WHERE id = ?",
                (doelvak["id"], week, code, str(nieuw_pad), bron_id))
    if doelvak["id"] != b["vak_id"]:
        # zoekindex mee laten verhuizen
        con.execute("""UPDATE zoekindex SET vak_id = ? WHERE soort = 'segment'
                       AND ref_id IN (SELECT id FROM segmenten WHERE bron_id = ?)""", (doelvak["id"], bron_id))
        con.execute("""UPDATE zoekindex SET vak_id = ? WHERE soort = 'slide'
                       AND ref_id IN (SELECT id FROM slides WHERE bron_id = ?)""", (doelvak["id"], bron_id))
    con.commit()
    koppel_week(cfg, con, b["vak_id"], b["week"])
    koppel_week(cfg, con, doelvak["id"], week)
    return code

"""Grotere oefenvormen die Claude maakt en de app speelt.

- casus:  een originele casus met 2–5 opbouwende vragen, nakijken met een puntenlijst (en optioneel via Claude);
- invul:  dezelfde soort casus, maar met open plekken die je vult uit een woordenbank (Duolingo-achtig);
- zaak:   een interactieve praktijkzaak met dossier, keuzes zonder weg terug en een nabespreking;
- arresten: kaarten voor het Arrestenduel (naam, ECLI, rechtsvraag, kernregel);
- meesterpad: per vak een kaart van onderwerpen met drie niveaus en een eindbaas.

Claude maakt de inhoud in Claude Desktop (MCP-tools) en slaat hem op als JSON; de app hoeft daarna geen
Claude meer om te spelen. Alles is vakonafhankelijk: rollen en procedures staan in de inhoud zelf.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
from collections import deque
from datetime import date, timedelta

from . import db

SCHEMA = """
CREATE TABLE IF NOT EXISTS oefenstukken (
    id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    soort TEXT NOT NULL,
    titel TEXT NOT NULL,
    weken TEXT NOT NULL DEFAULT '',
    onderwerp TEXT NOT NULL DEFAULT '',
    niveau INTEGER NOT NULL DEFAULT 2,
    inhoud TEXT NOT NULL,
    aangemaakt TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stuk_pogingen (
    id INTEGER PRIMARY KEY,
    stuk_id INTEGER NOT NULL REFERENCES oefenstukken(id) ON DELETE CASCADE,
    tijd TEXT NOT NULL,
    score REAL NOT NULL,
    max REAL NOT NULL,
    details TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS arresten (
    id INTEGER PRIMARY KEY,
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    naam TEXT NOT NULL,
    ecli TEXT NOT NULL DEFAULT '',
    datum TEXT NOT NULL DEFAULT '',
    instantie TEXT NOT NULL DEFAULT '',
    feiten TEXT NOT NULL DEFAULT '',
    rechtsvraag TEXT NOT NULL DEFAULT '',
    kernregel TEXT NOT NULL,
    thema TEXT NOT NULL DEFAULT '',
    week INTEGER,
    bron TEXT NOT NULL DEFAULT '',
    doos INTEGER NOT NULL DEFAULT 1,
    volgende_keer TEXT,
    UNIQUE (vak_id, naam)
);
CREATE TABLE IF NOT EXISTS meesterpad (
    vak_id INTEGER NOT NULL REFERENCES vakken(id) ON DELETE CASCADE,
    knoop TEXT NOT NULL,
    niveau INTEGER NOT NULL,
    tijd TEXT NOT NULL,
    PRIMARY KEY (vak_id, knoop, niveau)
);
"""

SOORTEN = ("casus", "invul", "zaak")


def zorg_voor_schema(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    con.commit()


# ------------------------------------------------------------------ instructies voor Claude

ALGEMEEN = """Algemene eisen (voor alle soorten):
- Origineel: verzin een nieuwe casus met eigen namen, plaatsen en feiten. Neem geen casus uit het materiaal, een
  oefentoets of een bekend arrest over; wel mag de casus op een bekend arrest lijken, zodat de student het moet herkennen.
- Juridisch juist volgens het Nederlandse recht en volgens wat er in dit vak is behandeld. Haal eerst het materiaal op
  (week_materiaal, lees_samenvatting, oefentoetsen voor de vraagstijl, jurisprudentie_materiaal) en gebruik de begrippen,
  schema's en arresten zoals de docent ze gebruikt. Verzin geen artikelnummers, arresten of ECLI's; twijfel je, laat het weg.
- Bronverwijzingen in de uitleg, zoals [W6-A1 1:37:21] of [W6-S2 p25], zodat de student kan nalezen.
- Niveau: 1 = basis (één vereiste toepassen), 2 = gemiddeld (meerdere vereisten, één twistpunt), 3 = tentamenniveau
  (meerdere leerstukken, verweren, afwegen, verwijzen naar jurisprudentie en literatuur).
- Velden "weken" (lijst met weeknummers waar de stof uit komt) en "onderwerp" (kort) altijd invullen.
- Schrijf in het Nederlands, helder en concreet. Geen markdown-koppen in tekstvelden; **vet** en lijstjes met "- " mogen.
"""

INSTRUCTIES = {
    "casus": ALGEMEEN + """
Soort "casus": een casusvraag zoals op het tentamen.
{
  "titel": "De bakker verhoogt zijn prijs",
  "weken": [6], "onderwerp": "Prijselasticiteit", "niveau": 2,
  "casus": "Volledige casustekst: 150–400 woorden, met alle relevante én een paar irrelevante feiten, data, bedragen.",
  "vragen": [
    {
      "vraag": "Welk begrip uit het college past bij wat de bakker meemaakt? Leg uit wanneer het van toepassing is.",
      "punten": 3,
      "modelantwoord": "Uitgewerkt antwoord zoals een docent het in een nakijkmodel zet.",
      "beoordeling": [ {"punt": "Noemt het juiste begrip", "punten": 0.5}, {"punt": "Benoemt de voorwaarden juist", "punten": 1.5}, ... ],
      "tip": "Optionele hint die de student mag openen voor hij antwoordt.",
      "bronnen": "[W6-S2 p25]"
    }
  ]
}
- 2 tot 5 vragen, OPBOUWEND: van herkennen (welk begrip, welke regel) via toepassen (feiten aan de theorie koppelen)
  naar tentamenniveau (tegenargument, bronnen uit het college, eindoordeel). Volg de manier waarop het vak toetst. Latere vragen bouwen voort op eerdere.
- "beoordeling" is een nakijklijst: concrete, afvinkbare punten die samen precies het puntentotaal van de vraag vormen.
""",
    "invul": ALGEMEEN + """
Soort "invul": een casus waarbij de student open plekken invult met woorden uit een woordenbank (zoals Duolingo).
{
  "titel": "...", "weken": [6], "onderwerp": "...", "niveau": 1,
  "casus": "Casustekst van 100–300 woorden.",
  "opdrachten": [
    {
      "vraag": "Vul de analyse van de bakker aan.",
      "tekst": "De vraag naar brood is [[1]]: na de prijsstijging daalt de afzet [[2]] dan de prijs stijgt. De [[3]] stijgt daardoor ...",
      "gaten": [
        {"id": 1, "antwoord": "inelastisch", "goed_ook": ["prijsinelastisch"], "uitleg": "Zie de definitie op [W6-S2 p25]."},
        {"id": 2, "antwoord": "minder sterk", "uitleg": "..."}
      ],
      "afleiders": ["elastisch", "sterker", "kostprijs", "marginale opbrengst"]
    }
  ]
}
- 2 tot 5 opdrachten, opbouwend (van begrippen invullen naar een volledige redenering).
- Per opdracht 3 tot 8 gaten, genummerd [[1]], [[2]] ... in de tekst; elk gat precies één keer.
- "antwoord" is kort (1–5 woorden). "afleiders" zijn foute maar geloofwaardige woorden (minstens evenveel als gaten),
  typische verwarringen: verwant begrip, verkeerde regel, omgekeerd verband, verkeerde volgorde.
""",
    "zaak": ALGEMEEN + """
Soort "zaak": een interactieve praktijkzaak (20–30 minuten). De student speelt een rol (bijv. advocaat van de verdachte,
officier van justitie, advocaat van een burger tegen een bestuursorgaan, advocaat in een civiele zaak) en doorloopt de
zaak van begin tot eind. Hij leest dossierstukken, maakt keuzes en ziet de gevolgen. Het doel is leren hoe het in de
praktijk gaat en waar je op moet letten.
{
  "titel": "Zaak De Wit: inbraak in de Kralingse Plaslaan",
  "rol": "Advocaat van de verdachte", "weken": [6, 7], "onderwerp": "Strafproces en bewijs", "niveau": 3,
  "briefing": "Wat de student weet bij de start: wie hij is, wat de opdracht is, welke termijnen er lopen.",
  "dossier": [
    {"id": "pv1", "titel": "Proces-verbaal van aanhouding", "soort": "proces-verbaal",
     "tekst": "Volledige, realistische tekst van het stuk (met datum, verbalisant, details en een paar bewust zwakke plekken).",
     "zichtbaar": true},
    {"id": "camera", "titel": "Camerabeelden tankstation (beschrijving)", "soort": "bewijs", "tekst": "...", "zichtbaar": false}
  ],
  "start": "k1",
  "knopen": {
    "k1": {
      "titel": "Eerste gesprek op het politiebureau",
      "tekst": "Wat er gebeurt, levendig en concreet. Verwijs naar dossierstukken waar dat helpt.",
      "keuzes": [
        {"tekst": "Adviseer je cliënt te zwijgen tot je het dossier hebt gezien", "naar": "k2a", "punten": 3, "impact": "groot",
         "gevolg": "Wat er direct door deze keuze gebeurt.",
         "les": "Waarom dit (on)verstandig is, met de juridische onderbouwing en bron.",
         "onthult": ["camera"]},
        {"tekst": "...", "naar": "k2b", "punten": -2, "impact": "groot", "gevolg": "...", "les": "..."}
      ]
    },
    "einde_goed": {"titel": "Vrijspraak", "tekst": "...", "einde": {"uitkomst": "Vrijspraak wegens onvoldoende wettig en overtuigend bewijs", "oordeel": "goed",
                   "nabespreking": "Wat de student goed deed, wat beter kon, welke leerstukken hier speelden."}}
  }
}
- 10 tot 15 beslismomenten op de beste route, 2 tot 4 keuzes per moment. Keuzes zijn realistisch en niet doorzichtig:
  ook de verkeerde keuzes moeten verleidelijk zijn (typische beginnersfouten, termijnen missen, verkeerd verweer).
- Er is GEEN weg terug: een keuze leidt naar een andere knoop, en een slechte keuze heeft blijvende gevolgen (een verloren
  verweer, een bekentenis, een gemiste termijn). Alleen bij keuzes met "impact": "klein" mag de student er één keer
  op terugkomen; gebruik dat voor keuzes die weinig uitmaken.
- Takken mogen weer samenkomen (zo blijft de zaak te overzien), maar zorg voor minstens 3 verschillende eindes
  (bijv. goed, matig, slecht), elk met een eerlijke "nabespreking".
- "punten": -3 tot +3 per keuze. "les" is verplicht bij elke keuze en is de kern van het leren: leg uit wat een
  ervaren jurist zou doen en waarom, met wetsartikel, arrest of collegebron.
- "onthult": dossierstukken die door deze keuze beschikbaar komen (bijv. na het opvragen van camerabeelden of een
  getuigenverhoor). Stukken met "zichtbaar": false zijn eerst verborgen.
- Volg de echte procedure van het rechtsgebied (bijv. strafrecht: aanhouding, verhoor, raadsman, dagvaarding,
  zitting met voorvragen en hoofdvragen art. 348/350 Sv; bestuursrecht: besluit, bezwaar binnen 6 weken, hoorzitting,
  beroep, abbb; privaatrecht: ingebrekestelling, dagvaarding, conclusies, vonnis).
""",
}

ARRESTEN_INSTRUCTIE = """Arrestkaarten voor het Arrestenduel. Haal eerst jurisprudentie_materiaal op (alle delen) en, waar
nodig, lees_bundel en uitspraak. Maak een kaart voor elke uitspraak die in college, op de slides of op de verplichte lijst
staat. Per kaart:
{"naam": "Elektriciteitsarrest", "ecli": "ECLI:NL:HR:1921:110", "datum": "23 mei 1921", "instantie": "HR",
 "feiten": "2–3 zinnen, zonder de naam van het arrest te verraden.",
 "rechtsvraag": "Eén zin.", "kernregel": "De regel in één of twee zinnen, zoals je hem op het tentamen opschrijft.",
 "thema": "Begrip 'goed' bij diefstal", "week": 6, "bron": "[W6-A1 1:22:29]"}
Verzin geen ECLI's of data: laat ze leeg als ze niet in het materiaal of op rechtspraak.nl staan.
"""


def instructies(soort: str) -> str:
    if soort == "arresten":
        return ARRESTEN_INSTRUCTIE
    if soort not in INSTRUCTIES:
        raise ValueError(f"Onbekende soort '{soort}'. Kies uit: casus, invul, zaak, arresten.")
    return INSTRUCTIES[soort] + "\nSla op met sla_oefenstuk_op(vak, soort, inhoud). Lees het controlerapport en herstel fouten."


# ------------------------------------------------------------------ controle

def _tekst(x) -> str:
    return str(x or "").strip()


def controleer(soort: str, d: dict) -> tuple[list[str], list[str]]:
    """(fouten, waarschuwingen). Met fouten wordt niet opgeslagen."""
    fout, let_op = [], []
    if not _tekst(d.get("titel")):
        fout.append("'titel' ontbreekt.")
    if not d.get("weken"):
        let_op.append("'weken' is leeg; dan is de casus niet per week te kiezen.")
    if soort in ("casus", "invul") and len(_tekst(d.get("casus"))) < 80:
        fout.append("'casus' ontbreekt of is te kort.")
    if soort == "casus":
        vragen = d.get("vragen") or []
        if not 2 <= len(vragen) <= 5:
            fout.append(f"Een casus heeft 2 tot 5 vragen (nu {len(vragen)}).")
        for i, v in enumerate(vragen, 1):
            if not _tekst(v.get("vraag")) or not _tekst(v.get("modelantwoord")):
                fout.append(f"Vraag {i}: 'vraag' en 'modelantwoord' zijn verplicht.")
            punten = v.get("beoordeling") or []
            if not punten:
                fout.append(f"Vraag {i}: 'beoordeling' (nakijkpunten) ontbreekt.")
            som = sum(float(p.get("punten") or 0) for p in punten)
            if v.get("punten") and abs(som - float(v["punten"])) > 0.01:
                let_op.append(f"Vraag {i}: nakijkpunten tellen op tot {som}, de vraag is {v['punten']} punten waard.")
    elif soort == "invul":
        opdr = d.get("opdrachten") or []
        if not 2 <= len(opdr) <= 5:
            fout.append(f"Een invulcasus heeft 2 tot 5 opdrachten (nu {len(opdr)}).")
        for i, o in enumerate(opdr, 1):
            ids_tekst = [int(x) for x in re.findall(r"\[\[(\d+)\]\]", _tekst(o.get("tekst")))]
            ids_gaten = [int(g.get("id", 0)) for g in o.get("gaten") or []]
            if not ids_tekst:
                fout.append(f"Opdracht {i}: geen gaten [[1]], [[2]] … in de tekst.")
            if sorted(ids_tekst) != sorted(ids_gaten):
                fout.append(f"Opdracht {i}: gaten in de tekst {sorted(ids_tekst)} komen niet overeen met 'gaten' {sorted(ids_gaten)}.")
            if len(set(ids_tekst)) != len(ids_tekst):
                fout.append(f"Opdracht {i}: een gat komt meer dan één keer voor.")
            if any(not _tekst(g.get("antwoord")) for g in o.get("gaten") or []):
                fout.append(f"Opdracht {i}: elk gat heeft een 'antwoord' nodig.")
            if len(o.get("afleiders") or []) < max(2, len(ids_gaten) // 2):
                let_op.append(f"Opdracht {i}: weinig afleiders; dan is het te makkelijk.")
    elif soort == "zaak":
        knopen = d.get("knopen") or {}
        if d.get("start") not in knopen:
            fout.append("'start' verwijst niet naar een bestaande knoop.")
        dossier_ids = {s.get("id") for s in d.get("dossier") or []}
        if not _tekst(d.get("rol")):
            fout.append("'rol' ontbreekt (bijv. 'Advocaat van de verdachte').")
        eindes = [k for k, n in knopen.items() if n.get("einde")]
        if len(eindes) < 2:
            fout.append("Een zaak heeft minstens 2 (liefst 3) verschillende eindes nodig.")
        for k, n in knopen.items():
            keuzes = n.get("keuzes") or []
            if n.get("einde"):
                if not _tekst(n["einde"].get("nabespreking")):
                    let_op.append(f"Einde '{k}': 'nabespreking' ontbreekt.")
                continue
            if not keuzes:
                fout.append(f"Knoop '{k}' heeft geen keuzes en is geen einde.")
            for j, c in enumerate(keuzes, 1):
                if c.get("naar") not in knopen:
                    fout.append(f"Knoop '{k}', keuze {j}: 'naar' ({c.get('naar')}) bestaat niet.")
                if not _tekst(c.get("les")):
                    fout.append(f"Knoop '{k}', keuze {j}: 'les' (uitleg) ontbreekt.")
                for s in c.get("onthult") or []:
                    if s not in dossier_ids:
                        fout.append(f"Knoop '{k}', keuze {j}: dossierstuk '{s}' bestaat niet.")
        if not fout and d.get("start") in knopen:
            # bereikbaarheid en lengte van de langste route zonder lussen
            gezien, rij = {d["start"]}, deque([d["start"]])
            while rij:
                for c in knopen[rij.popleft()].get("keuzes") or []:
                    if c["naar"] not in gezien:
                        gezien.add(c["naar"])
                        rij.append(c["naar"])
            los = set(knopen) - gezien
            if los:
                let_op.append(f"Knopen die nooit bereikt worden: {', '.join(sorted(los))}.")
            if not any(knopen[k].get("einde") for k in gezien):
                fout.append("Geen enkel einde is bereikbaar vanaf de start.")
            diepte = _langste_route(knopen, d["start"])
            if diepte < 8:
                let_op.append(f"De langste route heeft maar {diepte} beslismomenten; bedoeld zijn er 10–15.")
    return fout, let_op


def _langste_route(knopen: dict, start: str) -> int:
    best: dict[str, int] = {}

    def diep(k: str, pad: frozenset) -> int:
        if k in best:
            return best[k]
        n = knopen.get(k) or {}
        if n.get("einde") or not n.get("keuzes"):
            return 0
        waarden = [1 + diep(c["naar"], pad | {k}) for c in n["keuzes"] if c["naar"] not in pad]
        best[k] = max(waarden, default=1)
        return best[k]

    return diep(start, frozenset())


def sla_op(con: sqlite3.Connection, vak_naam: str, soort: str, inhoud: dict | str) -> str:
    zorg_voor_schema(con)
    vak = db.vak_of_fout(con, vak_naam)
    if soort not in SOORTEN:
        raise ValueError(f"Onbekende soort '{soort}'. Kies uit: {', '.join(SOORTEN)}.")
    if isinstance(inhoud, str):
        try:
            inhoud = json.loads(inhoud)
        except ValueError as e:
            raise ValueError(f"inhoud is geen geldige JSON: {e}")
    fout, let_op = controleer(soort, inhoud)
    if fout:
        return "Niet opgeslagen. Herstel eerst:\n- " + "\n- ".join(fout) + ("\nLet ook op:\n- " + "\n- ".join(let_op) if let_op else "")
    weken = ",".join(str(int(w)) for w in inhoud.get("weken") or [] if str(w).isdigit())
    cur = con.execute("""INSERT INTO oefenstukken (vak_id, soort, titel, weken, onderwerp, niveau, inhoud, aangemaakt)
                         VALUES (?,?,?,?,?,?,?,?)""",
                      (vak["id"], soort, _tekst(inhoud["titel"]), weken, _tekst(inhoud.get("onderwerp")),
                       int(inhoud.get("niveau") or 2), json.dumps(inhoud, ensure_ascii=False), db.nu()))
    con.commit()
    naam = {"casus": "Casus", "invul": "Invulcasus", "zaak": "Praktijkzaak"}[soort]
    uit = f"{naam} opgeslagen (id {cur.lastrowid}): {inhoud['titel']}. De student vindt hem in de app onder Oefenen."
    return uit + ("\nLet op (wel opgeslagen):\n- " + "\n- ".join(let_op) if let_op else "")


# ------------------------------------------------------------------ spelen

def _weken_lijst(s: str) -> list[int]:
    return [int(w) for w in (s or "").split(",") if w.strip().isdigit()]


def lijst(con: sqlite3.Connection, bereik: dict) -> list[dict]:
    zorg_voor_schema(con)
    vakken = [v for v in bereik.get("vakken") or [] if v]
    weken = set(int(w) for w in bereik.get("weken") or [])
    rijen = con.execute("""SELECT s.id, s.soort, s.titel, s.weken, s.onderwerp, s.niveau, s.aangemaakt, k.naam AS vak,
                           (SELECT COUNT(*) FROM stuk_pogingen p WHERE p.stuk_id = s.id) AS keer,
                           (SELECT MAX(score / NULLIF(max, 0)) FROM stuk_pogingen p WHERE p.stuk_id = s.id) AS beste
                           FROM oefenstukken s JOIN vakken k ON k.id = s.vak_id ORDER BY s.niveau, s.id""").fetchall()
    uit = []
    for r in rijen:
        w = _weken_lijst(r["weken"])
        if vakken and r["vak"] not in vakken:
            continue
        if weken and not (set(w) & weken):
            continue
        if bereik.get("onderwerp") and bereik["onderwerp"].lower() not in (r["onderwerp"] or "").lower():
            continue
        d = dict(r)
        d["weken"] = w
        if r["soort"] == "zaak":
            d["rol"] = json.loads(con.execute("SELECT inhoud FROM oefenstukken WHERE id = ?", (r["id"],)).fetchone()[0]).get("rol", "")
        uit.append(d)
    return uit


def haal(con: sqlite3.Connection, stuk_id: int) -> dict:
    zorg_voor_schema(con)
    r = con.execute("SELECT s.*, k.naam AS vak FROM oefenstukken s JOIN vakken k ON k.id = s.vak_id WHERE s.id = ?",
                    (stuk_id,)).fetchone()
    if not r:
        raise FileNotFoundError("Deze oefening bestaat niet (meer).")
    d = json.loads(r["inhoud"])
    d.update({"id": r["id"], "soort": r["soort"], "vak": r["vak"]})
    if r["soort"] == "invul":   # woordenbank per opdracht alvast samenstellen en husselen
        for o in d.get("opdrachten") or []:
            bank = [g["antwoord"] for g in o.get("gaten") or []] + list(o.get("afleiders") or [])
            random.shuffle(bank)
            o["bank"] = bank
    return d


def verwijder(con: sqlite3.Connection, stuk_id: int) -> None:
    con.execute("DELETE FROM oefenstukken WHERE id = ?", (stuk_id,))
    con.commit()


def poging(con: sqlite3.Connection, stuk_id: int, score: float, maximum: float, details: dict) -> dict:
    """Legt een gespeelde casus/zaak vast en geeft XP (via oefen_log, zodat reeks en dagdoel meetellen)."""
    from . import oefenen
    zorg_voor_schema(con)
    oefenen.zorg_voor_schema(con)
    s = con.execute("SELECT soort, vak_id FROM oefenstukken WHERE id = ?", (stuk_id,)).fetchone()
    if not s:
        raise FileNotFoundError("Deze oefening bestaat niet (meer).")
    con.execute("INSERT INTO stuk_pogingen (stuk_id, tijd, score, max, details) VALUES (?,?,?,?,?)",
                (stuk_id, db.nu(), score, maximum, json.dumps(details, ensure_ascii=False)))
    aandeel = max(0.0, score / maximum) if maximum else 0.0
    xp = round({"casus": 60, "invul": 40, "zaak": 120}[s["soort"]] * (0.25 + 0.75 * aandeel))
    con.execute("INSERT INTO oefen_log (tijd, dag, vraag_id, modus, score, xp) VALUES (?,?,?,?,?,?)",
                (db.nu(), date.today().isoformat(), None, s["soort"], aandeel, xp))
    con.commit()
    return {"xp": xp, "stand": oefenen.stand(con)}


# ------------------------------------------------------------------ arrestenduel

def sla_arresten_op(con: sqlite3.Connection, vak_naam: str, arresten: list[dict]) -> str:
    zorg_voor_schema(con)
    vak = db.vak_of_fout(con, vak_naam)
    nieuw = bij = 0
    for a in arresten:
        if not _tekst(a.get("naam")) or not _tekst(a.get("kernregel")):
            raise ValueError("Elk arrest heeft minstens 'naam' en 'kernregel' nodig.")
        velden = {k: _tekst(a.get(k)) for k in ("ecli", "datum", "instantie", "feiten", "rechtsvraag", "kernregel", "thema", "bron")}
        week = int(a["week"]) if str(a.get("week", "")).isdigit() else None
        r = con.execute("SELECT id FROM arresten WHERE vak_id = ? AND naam = ?", (vak["id"], _tekst(a["naam"]))).fetchone()
        if r:
            con.execute(f"UPDATE arresten SET {', '.join(k + ' = ?' for k in velden)}, week = ? WHERE id = ?",
                        (*velden.values(), week, r["id"]))
            bij += 1
        else:
            con.execute(f"INSERT INTO arresten (vak_id, naam, {', '.join(velden)}, week) VALUES (?, ?, {', '.join('?' * len(velden))}, ?)",
                        (vak["id"], _tekst(a["naam"]), *velden.values(), week))
            nieuw += 1
    con.commit()
    return f"{nieuw} arrestkaart(en) toegevoegd, {bij} bijgewerkt voor {vak['naam']}. Te spelen in de app: Oefenen › Arrestenduel."


def duel(con: sqlite3.Connection, vakken: list[str], rondes: int = 12) -> dict:
    """Rondes van vier soorten: koppelen (naam ↔ kernregel), welk arrest (feiten), rechtsvraag ↔ regel, ECLI/datum."""
    zorg_voor_schema(con)
    q = "SELECT a.*, k.naam AS vak FROM arresten a JOIN vakken k ON k.id = a.vak_id"
    rijen = [dict(r) for r in con.execute(q) if not vakken or r["vak"] in vakken]
    if len(rijen) < 4:
        return {"rondes": [], "aantal": len(rijen)}
    vandaag = date.today().isoformat()
    # zwakke en aan-de-beurt-kaarten eerst
    rijen.sort(key=lambda a: (bool(a["volgende_keer"]) and a["volgende_keer"] > vandaag, a["doos"], random.random()))
    uit = []
    soorten = ["koppel", "feiten", "regel", "ecli"]
    for i in range(rondes):
        soort = soorten[i % len(soorten)]
        kern = rijen[i % len(rijen)]
        anderen = random.sample([a for a in rijen if a["id"] != kern["id"]], 3)
        groep = anderen + [kern]
        random.shuffle(groep)
        if soort == "koppel":
            regels = groep[:]
            random.shuffle(regels)
            uit.append({"soort": "koppel", "namen": [{"id": a["id"], "tekst": a["naam"]} for a in groep],
                        "regels": [{"id": a["id"], "tekst": a["kernregel"]} for a in regels]})
        elif soort == "feiten" and kern["feiten"]:
            uit.append({"soort": "kies", "id": kern["id"], "vraag": "Welk arrest is dit?", "stam": kern["feiten"],
                        "opties": [{"id": a["id"], "tekst": a["naam"]} for a in groep], "uitleg": kern["kernregel"], "naam": kern["naam"]})
        elif soort == "regel" and kern["rechtsvraag"]:
            uit.append({"soort": "kies", "id": kern["id"], "vraag": f"{kern['naam']}: welke regel gaf de rechter?",
                        "stam": kern["rechtsvraag"], "opties": [{"id": a["id"], "tekst": a["kernregel"]} for a in groep],
                        "uitleg": kern["feiten"], "naam": kern["naam"]})
        elif soort == "ecli" and (kern["ecli"] or kern["datum"]):
            sleutel = "ecli" if kern["ecli"] and sum(bool(a["ecli"]) for a in groep) == 4 else "datum"
            if all(a[sleutel] for a in groep):
                uit.append({"soort": "kies", "id": kern["id"], "vraag": f"Bij welk arrest hoort {sleutel == 'ecli' and 'dit ECLI' or 'deze datum'}?",
                            "stam": f"{kern['instantie']} {kern[sleutel]}".strip(), "opties": [{"id": a["id"], "tekst": a["naam"]} for a in groep],
                            "uitleg": kern["kernregel"], "naam": kern["naam"]})
                continue
            uit.append({"soort": "kies", "id": kern["id"], "vraag": "Welk arrest hoort bij deze regel?", "stam": kern["kernregel"],
                        "opties": [{"id": a["id"], "tekst": a["naam"]} for a in groep], "uitleg": kern["feiten"], "naam": kern["naam"]})
        else:
            uit.append({"soort": "kies", "id": kern["id"], "vraag": "Welk arrest hoort bij deze regel?", "stam": kern["kernregel"],
                        "opties": [{"id": a["id"], "tekst": a["naam"]} for a in groep], "uitleg": kern["feiten"], "naam": kern["naam"]})
    return {"rondes": uit, "aantal": len(rijen), "namen": {a["id"]: a["naam"] for a in rijen}}


def arrest_antwoord(con: sqlite3.Connection, arrest_id: int, goed: bool) -> None:
    from .materiaal import INTERVAL_DAGEN
    r = con.execute("SELECT doos FROM arresten WHERE id = ?", (arrest_id,)).fetchone()
    if not r:
        return
    doos = min(5, r["doos"] + 1) if goed else 1
    con.execute("UPDATE arresten SET doos = ?, volgende_keer = ? WHERE id = ?",
                (doos, (date.today() + timedelta(days=INTERVAL_DAGEN[doos])).isoformat(), arrest_id))
    con.commit()


def arresten_overzicht(con: sqlite3.Connection) -> dict:
    zorg_voor_schema(con)
    return {r["vak"]: {"n": r["n"], "beheerst": r["b"]} for r in con.execute(
        """SELECT k.naam AS vak, COUNT(*) n, SUM(a.doos >= 4) b FROM arresten a JOIN vakken k ON k.id = a.vak_id
           GROUP BY k.naam""")}


# ------------------------------------------------------------------ meesterpad

NIVEAUS = ("Herkennen", "Toepassen", "Eindbaas")


def knopen(con: sqlite3.Connection, vak_naam: str) -> list[dict]:
    """De onderwerpen van een vak (stel_onderwerpen_in), of anders de lesweken met hun titel."""
    vak = db.vak_of_fout(con, vak_naam)
    ond = con.execute("SELECT naam, beschrijving, weken FROM onderwerpen WHERE vak_id = ? ORDER BY id", (vak["id"],)).fetchall()
    if ond:
        return [{"knoop": f"o:{o['naam']}", "titel": o["naam"], "uitleg": o["beschrijving"],
                 "weken": [int(w) for w in re.findall(r"\d+", o["weken"] or "")]} for o in ond]
    weken = sorted({r[0] for r in con.execute("SELECT DISTINCT week FROM bronnen WHERE vak_id = ? AND week > 0", (vak["id"],))}
                   | {r[0] for r in con.execute("SELECT DISTINCT week FROM vragen WHERE vak_id = ? AND week > 0", (vak["id"],))})
    uit = []
    for w in weken:
        sv = con.execute("""SELECT inhoud FROM samenvattingen WHERE vak_id = ? AND niveau = 'week' AND sleutel = ?
                            ORDER BY versie DESC LIMIT 1""", (vak["id"], str(w))).fetchone()
        titel = f"Week {w}"
        if sv:
            m = re.search(r"^#\s*Week\s*\d+\s*[·:\-–]\s*(.+)$", sv["inhoud"], re.M)
            if m:
                titel = m.group(1).strip()
        uit.append({"knoop": f"w:{w}", "titel": titel, "uitleg": f"Week {w}", "weken": [w]})
    return uit


def meesterpad(con: sqlite3.Connection, vak_naam: str) -> dict:
    from . import oefenen
    zorg_voor_schema(con)
    oefenen.zorg_voor_schema(con)
    vak = db.vak_of_fout(con, vak_naam)
    behaald = {(r["knoop"], r["niveau"]) for r in con.execute("SELECT knoop, niveau FROM meesterpad WHERE vak_id = ?", (vak["id"],))}
    vandaag = date.today().isoformat()
    stukken = lijst(con, {"vakken": [vak_naam]})
    uit = []
    for k in knopen(con, vak_naam):
        w = k["weken"]
        if w:
            rij = con.execute(f"""SELECT COUNT(*) n, SUM(soort = 'mc') mc, AVG(doos) d,
                                  SUM(volgende_keer IS NULL OR volgende_keer <= ?) open
                                  FROM vragen WHERE vak_id = ? AND week IN ({','.join('?' * len(w))})""",
                              (vandaag, vak["id"], *w)).fetchone()
        else:
            rij = {"n": 0, "mc": 0, "d": None, "open": 0}
        st = [s for s in stukken if s["soort"] in ("casus", "invul") and set(s["weken"]) & set(w)]
        niveaus = [n for n in (1, 2, 3) if (k["knoop"], n) in behaald]
        sterkte = round(((rij["d"] or 1) - 1) / 4 * 100) if rij["n"] else 0
        roest = bool(niveaus) and rij["n"] and (rij["open"] or 0) >= max(3, rij["n"] // 2)
        uit.append({**k, "vragen": rij["n"] or 0, "mc": rij["mc"] or 0, "open": rij["open"] or 0, "sterkte": sterkte,
                    "niveaus": niveaus, "roest": bool(roest), "stukken": [{"id": s["id"], "titel": s["titel"], "soort": s["soort"],
                                                                          "niveau": s["niveau"], "beste": s["beste"]} for s in st]})
    totaal = len(uit) * 3
    return {"vak": vak_naam, "knopen": uit, "voortgang": round(sum(len(k["niveaus"]) for k in uit) / totaal * 100) if totaal else 0,
            "eisen": {"1": "Quiz met minstens 5 vragen en 80% goed", "2": "Een casus of invulcasus van dit onderwerp met minstens 70%",
                      "3": "Toets op tijd van dit onderwerp met een 7,0 of hoger"}}


def niveau_gehaald(con: sqlite3.Connection, vak_naam: str, knoop: str, niveau: int) -> bool:
    """Registreert een gehaald niveau. Geeft True als het nieuw is."""
    zorg_voor_schema(con)
    vak = db.vak_of_fout(con, vak_naam)
    if con.execute("SELECT 1 FROM meesterpad WHERE vak_id = ? AND knoop = ? AND niveau = ?", (vak["id"], knoop, niveau)).fetchone():
        return False
    con.execute("INSERT INTO meesterpad (vak_id, knoop, niveau, tijd) VALUES (?,?,?,?)", (vak["id"], knoop, niveau, db.nu()))
    con.commit()
    return True

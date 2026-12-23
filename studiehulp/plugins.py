"""Het plugin-systeem van Collegio.

Twee soorten plugins:
  - Instellingen-plugins (soort 'thema' of 'uitbreiding' zonder code): kleuren, samenvattingsstijlen,
    meldingsregels en instellingen. Ze voeren niets uit en zijn daarom veilig, van wie ze ook komen.
  - Code-plugins (een 'uitbreiding' met "code": "plugin.py"): draaien Python in Collegio. Die laden alleen
    als ze Geverifieerd zijn (nagelezen en met controlecijfer in de ondertekende winkelindex) of als de
    ontwikkelaarsmodus aanstaat en de plugin in je eigen ontwikkelmap staat.

Mappen in de datamap:
  plugins/<id>/              geïnstalleerde plugins
  plugins/_vorige/<id>/      de vorige versie (voor terugzetten)
  plugins-ontwikkel/<id>/    eigen plugins in de ontwikkelaarsmodus
  plugin-data/<id>/          opslag die een plugin zelf mag gebruiken
Zie PLUGINS.md voor de handleiding voor makers.
"""
from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import shutil
import sqlite3
import sys
import threading
import time
import traceback
import zipfile
from pathlib import Path
from typing import Callable

COLLEGIO_API = "1.4"
VOORWAARDEN_VERSIE = "1"   # verhogen als de voorwaarden voor plugins veranderen: dan opnieuw akkoord vragen
ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*\.[a-z0-9]+(?:-[a-z0-9]+)*$")
VERSIE_RE = re.compile(r"^\d+\.\d+\.\d+$")
SOORTEN = {"thema", "uitbreiding"}
RECHTEN = {
    "netwerk": "maakt verbinding met internet (alleen de domeinen onder privacy)",
    "inloggen": "opent een inlogvenster voor een website",
    "bestanden_lezen": "leest je collegemateriaal en samenvattingen",
    "bestanden_schrijven": "voegt bestanden of samenvattingen toe",
    "planning": "leest en wijzigt je planning",
    "meldingen": "laat Windows-meldingen zien",
    "claude": "geeft Claude extra gereedschap",
    "indeling": "past de indeling van het dashboard en het menu aan",
    "schrijfwensen": "geeft Claude schrijfwensen voor je samenvattingen (je leest ze bij de instellingen van de plugin)",
    "ontwikkelaar": "geeft ontwikkelgereedschap (werkt alleen als de ontwikkelaarsmodus aan staat)",
}
GEBEURTENISSEN = {
    "app_gestart": "Collegio is gestart",
    "dagstart": "de eerste keer dat Collegio vandaag opent",
    "college_binnen": "een opname is uitgeschreven ({vak}, {titel})",
    "ophalen_klaar": "ophalen uit Canvas en Panopto is klaar",
    "taak_afgevinkt": "je hebt een taak afgevinkt ({titel})",
}
THEMA_KLEUREN = {"accent", "accent-donker", "accent-licht", "accent-rand", "bg", "vlak", "zijbalk", "tekst", "tekst-2",
                 "zacht", "zachter", "lijn", "lijn-sterk", "goed", "goed-licht", "waarsch", "waarsch-licht", "fout",
                 "fout-licht"}
INSTELLING_TYPEN = {"tekst", "tekstvak", "url", "getal", "bereik", "schakelaar", "keuze", "kleur", "geheim"}
MAAT_VARIABELEN = {"r": "px", "r-klein": "px", "tekstgrootte": "px", "paginabreedte": "px"}   # instelbaar via css_var
KAART_NAAR = {"planning", "leren", "plugins", "instellingen", "dashboard"}
# Indeling (1.2, uitgebreid in 1.4): wat een plugin op het dashboard, in de zijbalk en in de bovenbalk mag verplaatsen,
# vergroten of verbergen. Meldingen over fouten, Plugins en Instellingen blijven altijd bereikbaar.
DASH_BLOKKEN = {"kop", "aandacht", "beurt", "vandaag", "samenvatten", "kaarten", "nieuw", "verder"}
DASH_VERBERGBAAR = DASH_BLOKKEN - {"aandacht"}
DASH_ZONES = {"boven", "hoofd", "zij", "onder"}
PAGINABREEDTES = {"smal", "normaal", "breed", "vol"}
MENU_VERBERGBAAR = {"planning", "leren", "vakken", "panelen", "merk", "toevoegen"}
MENU_VOLGORDE = {"dashboard", "planning", "leren", "vakken", "panelen", "plugins", "instellingen"}
MENU_PANELEN = {"pictogrammen", "lijst"}
MENU_VAKKEN = {"lijst", "compact"}
MARKERING_KLEUREN = {"geel", "groen", "blauw", "roze"}
# Pakketten die met Collegio worden meegeleverd. De kern heeft geen studierichting; een pakket voegt die toe.
PAKKETTEN_MAP = Path(__file__).parent / "pakketten"
RECHTEN_PAKKET = "collegio-app.rechten"
TOEGESTANE_BESTANDEN = {".json", ".py", ".css", ".md", ".txt", ".png", ".jpg", ".jpeg", ".svg", ".webp", ".woff2", ".html", ".js"}
HEX_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
MAX_PAKKET = 20 * 2**20

# ------------------------------------------------------------------ ingebouwde onderdelen
INGEBOUWD = [
    {"id": "collegio.canvas", "naam": "Canvas en Panopto", "beschrijving": "Haalt slides, artikelen, opnames en kennisclips op",
     "kern": True},
    {"id": "collegio.planning", "schakel": "planning", "naam": "Planning",
     "beschrijving": "Taken per college en per week, met tentamenaftelling op het dashboard"},
    {"id": "collegio.rooster", "schakel": "rooster", "naam": "Rooster (MyTimetable)",
     "beschrijving": "Colleges en tentamens met tijd en zaal uit je EUR-rooster"},
    {"id": "collegio.leren", "schakel": "leren", "naam": "Leren",
     "beschrijving": "Quiz, flashcards, toets op tijd, casussen, praktijkzaken en Meesterpad"},
    {"id": "collegio.duel", "schakel": "duel", "naam": "Arrestenduel",
     "beschrijving": "Arresten, kernregels en ECLI-nummers koppelen, tegen de klok"},
    {"id": "collegio.ocr", "naam": "Tekstherkenning", "beschrijving": "Maakt gescande pdf's en toetsinzages doorzoekbaar",
     "kern": True},
    {"id": "collegio.transcriptie", "naam": "Transcriptie", "beschrijving": "Schrijft colleges uit; kiest zelf de snelste instellingen voor je computer",
     "kern": True, "instellingen_pagina": "computer"},
    {"id": "collegio.claude", "naam": "Claude Desktop", "beschrijving": "Samenvattingen, oefenvragen en planning maken met Claude",
     "kern": True, "instellingen_pagina": "koppelingen"},
]


class PluginFout(ValueError):
    pass


# ------------------------------------------------------------------ mappen en staat
def mappen(basis: Path) -> dict[str, Path]:
    m = {"plugins": basis / "plugins", "vorige": basis / "plugins" / "_vorige", "ontwikkel": basis / "plugins-ontwikkel",
         "data": basis / "plugin-data", "publiceren": basis / "plugins-publiceren"}
    for p in m.values():
        p.mkdir(parents=True, exist_ok=True)
    return m


def _meta(con: sqlite3.Connection, sleutel: str, standaard):
    r = con.execute("SELECT waarde FROM meta WHERE sleutel = ?", (sleutel,)).fetchone()
    try:
        return json.loads(r[0]) if r else standaard
    except (ValueError, TypeError):
        return standaard


def _zet_meta(con: sqlite3.Connection, sleutel: str, waarde) -> None:
    con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES (?, ?)", (sleutel, json.dumps(waarde, ensure_ascii=False)))
    con.commit()


def staat(con: sqlite3.Connection) -> dict:
    """{id: {"aan": bool, "instellingen": {...}, "bron": "winkel"|"bestand", "sha256": "...", "geverifieerd": bool}}"""
    return _meta(con, "plugins_staat", {})


def zet_staat(con: sqlite3.Connection, s: dict) -> None:
    _zet_meta(con, "plugins_staat", s)


# ------------------------------------------------------------------ controle van een plugin
def _versie_tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:3]) or (0,)


def past_bij_app(eis: str) -> bool:
    """'>=1.0' of '1.x': past deze plugin bij COLLEGIO_API?"""
    eis = (eis or ">=1.0").strip()
    m = re.match(r"^(>=|==)?\s*(\d+)(?:\.(\d+|x))?", eis)
    if not m:
        return False
    hoofd, sub = int(m.group(2)), m.group(3)
    a_hoofd, a_sub = _versie_tuple(COLLEGIO_API)[:2]
    if hoofd != a_hoofd:
        return False
    if sub in (None, "x"):
        return True
    return int(sub) == a_sub if m.group(1) == "==" else int(sub) <= a_sub


_CSS_VERBODEN = re.compile(r"@import|expression\s*\(|javascript:|behavior\s*:|-moz-binding|url\s*\(\s*['\"]?\s*(?!data:|\.?/?[\w\-./]+['\"]?\s*\))", re.I)


def controleer_css(css: str) -> list[str]:
    fouten = []
    if _CSS_VERBODEN.search(css):
        fouten.append("De CSS mag geen @import, scripts of adressen buiten de plugin bevatten (privacy).")
    if len(css) > 200_000:
        fouten.append("De CSS is te groot (max. 200 kB).")
    return fouten


def _controleer_instelling(s: dict) -> list[str]:
    f = []
    k, t = s["sleutel"], s["type"]
    if t == "keuze":
        opties = s.get("opties") or []
        if not opties:
            f.append(f"instelling '{k}' van type keuze heeft 'opties' nodig.")
        for o in opties:
            if isinstance(o, dict):
                if "waarde" not in o:
                    f.append(f"instelling '{k}': elke optie heeft een 'waarde'.")
                if o.get("css"):
                    f += [f"instelling '{k}': {x}" for x in controleer_css(str(o["css"]))]
    if t == "kleur" and s.get("standaard") and not HEX_RE.match(str(s["standaard"])):
        f.append(f"instelling '{k}': standaard moet een hexkleur zijn.")
    if t == "bereik":
        try:
            lo, hi, stap = float(s["min"]), float(s["max"]), float(s.get("stap", 1))
            assert lo < hi and stap > 0
        except (KeyError, ValueError, TypeError, AssertionError):
            f.append(f"instelling '{k}' van type bereik heeft 'min' < 'max' en een positieve 'stap' nodig.")
    if s.get("css_var"):
        v = s["css_var"]
        if t == "kleur" and v not in THEMA_KLEUREN:
            f.append(f"instelling '{k}': css_var voor een kleur moet een van {', '.join(sorted(THEMA_KLEUREN))} zijn.")
        elif t in ("bereik", "getal") and v not in MAAT_VARIABELEN:
            f.append(f"instelling '{k}': css_var voor een maat moet een van {', '.join(sorted(MAAT_VARIABELEN))} zijn.")
        elif t not in ("kleur", "bereik", "getal"):
            f.append(f"instelling '{k}': css_var kan alleen bij kleur, bereik of getal.")
    if s.get("css"):
        if t != "schakelaar":
            f.append(f"instelling '{k}': 'css' kan alleen bij een schakelaar (of per optie bij keuze).")
        else:
            f += [f"instelling '{k}': {x}" for x in controleer_css(str(s["css"]))]
    return f


def waarden(man: dict, info: dict) -> dict:
    """Ingestelde waarden, aangevuld met de standaardwaarden uit plugin.json."""
    uit = {d["sleutel"]: d.get("standaard") for d in man.get("instellingen", []) or [] if isinstance(d, dict) and "sleutel" in d}
    uit.update((info or {}).get("instellingen", {}) or {})
    return uit


def _invullen(tekst: str, w: dict) -> str:
    return re.sub(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}", lambda m: "" if w.get(m.group(1)) is None else str(w.get(m.group(1))), tekst)


def instellingen_css(man: dict, info: dict) -> str:
    """CSS die uit de instellingen van een plugin volgt: variabelen en vooraf vastgelegde stukjes."""
    w = waarden(man, info)
    vars_, stukken = [], []
    for d in man.get("instellingen", []) or []:
        if not isinstance(d, dict):
            continue
        v = w.get(d.get("sleutel"))
        if d.get("css_var") and v not in (None, ""):
            if d["type"] == "kleur" and HEX_RE.match(str(v)):
                vars_.append(f"--{d['css_var']}: {v}")
            elif d["type"] in ("bereik", "getal"):
                try:
                    vars_.append(f"--{d['css_var']}: {float(v):g}{MAAT_VARIABELEN.get(d['css_var'], '')}")
                except (TypeError, ValueError):
                    pass
        if d.get("type") == "schakelaar" and d.get("css") and v:
            stukken.append(str(d["css"]))
        if d.get("type") == "keuze":
            for o in d.get("opties", []):
                if isinstance(o, dict) and str(o.get("waarde")) == str(v) and o.get("css"):
                    stukken.append(str(o["css"]))
    stukken = [c for c in stukken if not controleer_css(c)]
    regels = ([f":root {{ {'; '.join(vars_)}; }}"] if vars_ else []) + stukken
    return "\n".join(regels)


_TAALCHECK: dict[str, tuple] = {}


def controleer(map_: Path) -> tuple[dict, list[str], list[str]]:
    """Controleert een pluginmap. Geeft (manifest, fouten, waarschuwingen)."""
    fouten: list[str] = []
    waarsch: list[str] = []
    pad = map_ / "plugin.json"
    if not pad.exists():
        return {}, ["plugin.json ontbreekt."], []
    try:
        m = json.loads(pad.read_text(encoding="utf-8"))
    except ValueError as e:
        return {}, [f"plugin.json is geen geldige JSON: {e}"], []
    if not isinstance(m, dict):
        return {}, ["plugin.json moet een object zijn."], []

    def eis(veld, soort=str):
        if not isinstance(m.get(veld), soort) or (soort is str and not m[veld].strip()):
            fouten.append(f"Veld '{veld}' ontbreekt of is ongeldig.")
    for v in ("id", "naam", "versie", "soort", "beschrijving"):
        eis(v)
    eis("maker", dict)
    if fouten:
        return m, fouten, waarsch
    if not ID_RE.match(m["id"]):
        fouten.append("id moet de vorm 'maker.naam' hebben: kleine letters, cijfers en streepjes (bijv. 'jan.donker-thema').")
    if m["id"].startswith("collegio."):
        fouten.append("id's die met 'collegio.' beginnen zijn voor ingebouwde onderdelen.")
    if not VERSIE_RE.match(m["versie"]):
        fouten.append("versie moet de vorm 1.0.0 hebben.")
    if m["soort"] not in SOORTEN:
        fouten.append(f"soort moet een van {sorted(SOORTEN)} zijn.")
    if not (m["maker"].get("naam") or "").strip():
        fouten.append("maker.naam ontbreekt.")
    if not past_bij_app(m.get("collegio", ">=1.0")):
        fouten.append(f"Deze plugin is gemaakt voor Collegio {m.get('collegio')}; deze app heeft plugin-versie {COLLEGIO_API}.")
    if len(m["beschrijving"]) > 300:
        waarsch.append("De beschrijving is lang; in de winkel worden de eerste 300 tekens getoond.")
    rechten = m.get("rechten", [])
    if not isinstance(rechten, list) or any(r not in RECHTEN for r in rechten):
        fouten.append(f"rechten mogen alleen bevatten: {', '.join(sorted(RECHTEN))}.")
        rechten = []
    privacy = m.get("privacy", {})
    naar = privacy.get("stuurt_naar", []) if isinstance(privacy, dict) else None
    if not isinstance(naar, list):
        fouten.append("privacy.stuurt_naar moet een lijst met domeinen zijn (leeg als er niets wordt verstuurd).")
        naar = []
    if "netwerk" in rechten and not naar:
        fouten.append("Een plugin met het recht 'netwerk' moet onder privacy.stuurt_naar noemen waarheen.")
    if naar and "netwerk" not in rechten:
        fouten.append("privacy.stuurt_naar noemt domeinen, maar het recht 'netwerk' ontbreekt.")
    if privacy.get("opnames") or privacy.get("transcripten"):
        fouten.append("Plugins mogen opnames en transcripten nooit versturen. Dat is een vaste regel van Collegio.")

    code = m.get("code")
    if code:
        if m["soort"] != "uitbreiding":
            fouten.append("Alleen een 'uitbreiding' mag code bevatten; een thema niet.")
        if not (isinstance(code, str) and code.endswith(".py") and "/" not in code and "\\" not in code
                and (map_ / code).exists()):
            fouten.append("code moet de naam van een .py-bestand in de pluginmap zijn, bijv. \"plugin.py\".")
        elif "def registreer" not in (map_ / code).read_text(encoding="utf-8", errors="replace"):
            fouten.append(f"{code} moet een functie registreer(collegio) bevatten.")
    else:
        for r in ("netwerk", "inloggen", "bestanden_schrijven", "claude"):
            if r in rechten:
                waarsch.append(f"Het recht '{r}' heeft alleen zin met code.")

    t = m.get("thema")
    if t is not None:
        if not isinstance(t, dict):
            fouten.append("thema moet een object zijn.")
        else:
            for k, v in (t.get("kleuren") or {}).items():
                if k not in THEMA_KLEUREN:
                    fouten.append(f"Onbekende themakleur '{k}'. Toegestaan: {', '.join(sorted(THEMA_KLEUREN))}.")
                elif not re.match(r"^#[0-9a-fA-F]{3,8}$", str(v)):
                    fouten.append(f"Themakleur '{k}' moet een hexkleur zijn, bijv. #3f51b5.")
            if t.get("css"):
                cp = map_ / str(t["css"])
                if not cp.exists() or cp.suffix != ".css":
                    fouten.append("thema.css verwijst naar een .css-bestand dat niet bestaat.")
                else:
                    fouten += controleer_css(cp.read_text(encoding="utf-8", errors="replace"))
    if m["soort"] == "thema" and not t:
        fouten.append("Een plugin van soort 'thema' heeft een onderdeel 'thema' nodig.")

    for i, s in enumerate(m.get("sjablonen", []) or []):
        if not isinstance(s, dict) or not str(s.get("naam", "")).strip() or not str(s.get("tekst", "")).strip():
            fouten.append(f"sjablonen[{i}] heeft een 'naam' en een 'tekst' nodig.")
        elif len(s["tekst"]) > SJABLOON_MAX:
            fouten.append(f"sjablonen[{i}] is te lang (max. {SJABLOON_MAX} tekens).")
    if len(m.get("sjablonen", []) or []) > 20:
        fouten.append("Een plugin heeft hooguit 20 sjablonen.")
    if m.get("sjablonen") and "schrijfwensen" not in rechten:
        waarsch.append("Deze plugin geeft Claude schrijfwensen (sjablonen). Zet het recht 'schrijfwensen' in je manifest; "
                       "Collegio toont het anders zelf, zodat de student weet wat er gebeurt.")
    for i, r in enumerate(m.get("meldingen", []) or []):
        if not isinstance(r, dict) or r.get("bij") not in GEBEURTENISSEN or not str(r.get("tekst", "")).strip():
            fouten.append(f"meldingen[{i}] heeft 'bij' (een van {', '.join(GEBEURTENISSEN)}) en 'tekst' nodig.")
    if m.get("meldingen") and "meldingen" not in rechten:
        fouten.append("Een plugin met meldingen heeft het recht 'meldingen' nodig.")
    sleutels = set()
    for i, s in enumerate(m.get("instellingen", []) or []):
        if not isinstance(s, dict) or not re.match(r"^[a-z][a-z0-9_]*$", str(s.get("sleutel", ""))) \
                or s.get("type") not in INSTELLING_TYPEN or not s.get("label"):
            fouten.append(f"instellingen[{i}] heeft 'sleutel' (kleine letters), 'type' ({', '.join(sorted(INSTELLING_TYPEN))}) en 'label' nodig.")
        elif s["sleutel"] in sleutels:
            fouten.append(f"instellingen: sleutel '{s['sleutel']}' komt dubbel voor.")
        else:
            sleutels.add(s["sleutel"])
            fouten += _controleer_instelling(s)
    if m.get("plek") not in (None, "koppelingen", "plugins"):
        fouten.append("plek moet 'koppelingen' of 'plugins' zijn.")
    # instellingen gebruiken in sjablonen, meldingen en kaarten
    for i, sj in enumerate(m.get("sjablonen", []) or []):
        if isinstance(sj, dict):
            if sj.get("als") and sj["als"] not in sleutels:
                fouten.append(f"sjablonen[{i}].als verwijst naar een onbekende instelling '{sj['als']}'.")
            for naam in re.findall(r"\{\{\s*([a-z][a-z0-9_]*)\s*\}\}", str(sj.get("tekst", ""))):
                if naam not in sleutels:
                    waarsch.append(f"sjablonen[{i}] gebruikt {{{{{naam}}}}}, maar er is geen instelling met die sleutel.")
    for i, r in enumerate(m.get("meldingen", []) or []):
        if isinstance(r, dict) and r.get("als_instelling") and r["als_instelling"] not in sleutels:
            fouten.append(f"meldingen[{i}].als_instelling verwijst naar een onbekende instelling.")
    kaarten = m.get("kaarten", []) or []
    if len(kaarten) > 3:
        fouten.append("Een plugin mag hooguit 3 dashboardkaarten hebben.")
    for i, k in enumerate(kaarten):
        if not isinstance(k, dict) or not str(k.get("titel", "")).strip() or not str(k.get("tekst", "")).strip():
            fouten.append(f"kaarten[{i}] heeft een 'titel' en een 'tekst' nodig.")
            continue
        if len(k["titel"]) > 60 or len(k["tekst"]) > 300:
            fouten.append(f"kaarten[{i}]: titel max. 60 en tekst max. 300 tekens.")
        if k.get("als") and k["als"] not in sleutels:
            fouten.append(f"kaarten[{i}].als verwijst naar een onbekende instelling.")
        knop = k.get("knop")
        if knop is not None:
            naar = str((knop or {}).get("naar", ""))
            if not str((knop or {}).get("tekst", "")).strip() or not (naar in KAART_NAAR or naar.startswith("vak:")
                    or naar.startswith("paneel:") or re.match(r"^https://[\w.-]+(/\S*)?$", naar)):
                fouten.append(f"kaarten[{i}].knop heeft 'tekst' en 'naar' nodig ({', '.join(sorted(KAART_NAAR))}, vak:Naam, paneel:id of een https-adres).")
    panelen = m.get("panelen", []) or []
    paneel_ids = set()
    if len(panelen) > 5:
        fouten.append("Een plugin mag hooguit 5 panelen hebben.")
    for i, pn in enumerate(panelen):
        if not isinstance(pn, dict) or not re.match(r"^[a-z][a-z0-9-]*$", str(pn.get("id", ""))) or not str(pn.get("titel", "")).strip():
            fouten.append(f"panelen[{i}] heeft een 'id' (kleine letters) en een 'titel' nodig.")
            continue
        paneel_ids.add(pn["id"])
        b = str(pn.get("bestand", ""))
        if not b.endswith(".html") or ".." in Path(b).parts or not (map_ / b).is_file():
            fouten.append(f"panelen[{i}].bestand moet een .html-bestand in de pluginmap zijn.")
        if pn.get("plek", "plugin") not in ("menu", "plugin", "dashboard"):
            fouten.append(f"panelen[{i}].plek moet 'menu', 'plugin' of 'dashboard' zijn.")
        if pn.get("hoogte") is not None and not (isinstance(pn["hoogte"], int) and 80 <= pn["hoogte"] <= 600):
            fouten.append(f"panelen[{i}].hoogte moet een getal van 80 tot 600 zijn.")
    for i, k in enumerate(kaarten):
        naar = str(((k or {}).get("knop") or {}).get("naar", "")) if isinstance(k, dict) else ""
        if naar.startswith("paneel:") and naar[7:] not in paneel_ids:
            fouten.append(f"kaarten[{i}].knop verwijst naar een onbekend paneel.")
    talen = m.get("talen")
    if talen is not None:
        if not isinstance(talen, list) or not 0 < len(talen) <= 30:
            fouten.append("talen moet een lijst met 1 tot 30 talen zijn.")
        else:
            sleutels = {s.get("sleutel"): s for s in m.get("instellingen", []) or [] if isinstance(s, dict)}
            if sleutels.get("taal", {}).get("type") != "keuze":
                fouten.append("Een plugin met talen heeft een instelling 'taal' van het type keuze nodig.")
            for i, t in enumerate(talen):
                if not isinstance(t, dict) or not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z]{2,4})?", str(t.get("code", ""))) or not t.get("naam"):
                    fouten.append(f"talen[{i}] heeft een 'code' (bijv. 'en') en een 'naam' nodig.")
                    continue
                if t.get("richting", "ltr") not in ("ltr", "rtl"):
                    fouten.append(f"talen[{i}].richting moet 'ltr' of 'rtl' zijn.")
                b = map_ / str(t.get("bestand", ""))
                try:
                    st = b.stat()
                    if st.st_size > 2 * 2**20:
                        fouten.append(f"talen[{i}]: het bestand is te groot (max. 2 MB).")
                    elif _TAALCHECK.get(str(b)) != (st.st_mtime, st.st_size):   # elk bestand maar één keer echt nalopen
                        d = json.loads(b.read_text(encoding="utf-8"))
                        if not isinstance(d, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in d.items()):
                            raise ValueError
                        _TAALCHECK[str(b)] = (st.st_mtime, st.st_size)
                except (OSError, ValueError):
                    fouten.append(f"talen[{i}].bestand moet een JSON-bestand in de plugin zijn met teksten: {{\"Nederlands\": \"vertaling\"}}.")
    mk = m.get("markeringen")
    if mk is not None and (not isinstance(mk, dict) or set(mk) - MARKERING_KLEUREN
                           or any(not isinstance(v, str) or not 0 < len(v.strip()) <= 30 for v in mk.values())):
        fouten.append(f"markeringen: geef een korte naam (max. 30 tekens) per kleur, uit {', '.join(sorted(MARKERING_KLEUREN))}.")
    if m.get("indeling") == {"vrij": True} and "indeling" not in (m.get("rechten") or []):
        fouten.append("Een vrije indeling ({\"vrij\": true}) vraagt het recht 'indeling'.")
    fouten += _controleer_indeling(m.get("indeling"), {pn["id"] for pn in panelen if isinstance(pn, dict) and pn.get("plek") == "dashboard" and pn.get("id")},
                                   {s.get("sleutel") for s in m.get("instellingen", []) or [] if isinstance(s, dict) and s.get("type") == "schakelaar"})
    if any(f.suffix.lower() in (".html", ".js") for f in map_.rglob("*") if f.is_file()) and not panelen:
        fouten.append(".html- en .js-bestanden mogen alleen in een plugin met panelen.")

    for f in map_.rglob("*"):
        if f.is_file() and "__pycache__" not in f.parts and f.suffix.lower() not in TOEGESTANE_BESTANDEN:
            fouten.append(f"Bestandstype niet toegestaan: {f.relative_to(map_)} (toegestaan: {', '.join(sorted(TOEGESTANE_BESTANDEN))}).")
    if m.get("icoon") and not (map_ / str(m["icoon"])).exists():
        waarsch.append("Het icoon uit plugin.json bestaat niet; de winkel toont dan de eerste letter.")
    return m, fouten, waarsch


# ------------------------------------------------------------------ installeren
def _pakket_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def pak_in(map_: Path) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for f in sorted(map_.rglob("*")):
            if f.is_file() and "__pycache__" not in f.parts:
                z.write(f, f.relative_to(map_).as_posix())
    return buf.getvalue()


class VervangVraag(PluginFout):
    """Een plugin uit een bestand zou een plugin uit de winkel vervangen: eerst de student vragen."""


EIGEN_NAAMRUIMTE = "collegio-app."


def installeer_pakket(con: sqlite3.Connection, basis: Path, data: bytes, bron: str = "bestand",
                      geverifieerd: bool = False, mag_code: bool = False, vervang: bool = False) -> dict:
    """Installeert een zip. Code-plugins alleen als geverifieerd of in de ontwikkelaarsmodus (mag_code)."""
    if len(data) > MAX_PAKKET:
        raise PluginFout("Het pakket is te groot (max. 20 MB).")
    m = mappen(basis)
    tijdelijk = m["plugins"] / f"_nieuw_{int(time.time() * 1000)}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            namen = z.namelist()
            if sum(i.file_size for i in z.infolist()) > 4 * MAX_PAKKET:
                raise PluginFout("Het pakket is uitgepakt te groot.")
            # Sta toe dat alles in één bovenmap zit (zoals een GitHub-download)
            voorvoegsel = ""
            if "plugin.json" not in namen:
                kandidaten = [n for n in namen if n.count("/") == 1 and n.endswith("/plugin.json")]
                if len(kandidaten) != 1:
                    raise PluginFout("Geen plugin.json gevonden in het pakket.")
                voorvoegsel = kandidaten[0][: -len("plugin.json")]
            for info in z.infolist():
                if info.is_dir() or not info.filename.startswith(voorvoegsel):
                    continue
                rel = info.filename[len(voorvoegsel):]
                doel = (tijdelijk / rel).resolve()
                if not binnen(tijdelijk, doel) or rel.startswith(("/", "\\")) or ".." in Path(rel).parts:
                    raise PluginFout(f"Ongeldig pad in het pakket: {info.filename}")
                doel.parent.mkdir(parents=True, exist_ok=True)
                doel.write_bytes(z.read(info))
    except zipfile.BadZipFile:
        shutil.rmtree(tijdelijk, ignore_errors=True)
        raise PluginFout("Dit is geen geldig pluginpakket (zip).") from None
    except Exception:
        shutil.rmtree(tijdelijk, ignore_errors=True)
        raise
    man, fouten, _ = controleer(tijdelijk)
    if not fouten and bron == "bestand" and str(man.get("id", "")).startswith(EIGEN_NAAMRUIMTE) and not mag_code:
        fouten.append(f"Plugins met een id die begint met '{EIGEN_NAAMRUIMTE}' komen alleen uit de winkel of uit Collegio zelf. "
                      "Een pakket uit een bestand mag die naam niet gebruiken.")
    if not fouten and bron == "bestand" and not vervang:
        vorige_bron = staat(con).get(man.get("id"), {}).get("bron")
        if vorige_bron in ("winkel", "meegeleverd"):
            shutil.rmtree(tijdelijk, ignore_errors=True)
            raise VervangVraag(f"Je hebt {man.get('naam', man.get('id'))} al uit de winkel. Dit bestand zou die versie vervangen "
                               "door een versie die niemand heeft nagekeken.")
    if not fouten and man.get("code") and not (geverifieerd or mag_code):
        fouten.append("Dit is een plugin met code. Die kun je alleen installeren als hij Geverifieerd is in de winkel, "
                      "of in de ontwikkelaarsmodus.")
    if fouten:
        shutil.rmtree(tijdelijk, ignore_errors=True)
        raise PluginFout("Deze plugin klopt niet:\n- " + "\n- ".join(fouten))
    pid = man["id"]
    doel = m["plugins"] / pid
    if doel.exists():
        oud = m["vorige"] / pid
        shutil.rmtree(oud, ignore_errors=True)
        shutil.move(str(doel), str(oud))
    shutil.move(str(tijdelijk), str(doel))
    s = staat(con)
    vorig = s.get(pid, {})
    s[pid] = {"aan": vorig.get("aan", True), "instellingen": vorig.get("instellingen", {}), "bron": bron,
              "sha256": _pakket_hash(data), "geverifieerd": bool(geverifieerd), "versie": man["versie"],
              "geinstalleerd": time.strftime("%Y-%m-%d %H:%M"), "geblokkeerd": False}
    if man["soort"] == "thema" and s[pid]["aan"]:
        _een_thema_aan(s, pid, basis)
    zet_staat(con, s)
    return man


def verwijder(con: sqlite3.Connection, basis: Path, pid: str) -> None:
    m = mappen(basis)
    if not ID_RE.match(pid):
        raise PluginFout("Onbekende plugin.")
    weg = basis / "_verwijderd" / "plugins" / f"{pid}-{int(time.time())}"
    weg.parent.mkdir(parents=True, exist_ok=True)
    if (m["plugins"] / pid).exists():
        shutil.move(str(m["plugins"] / pid), str(weg))
    shutil.rmtree(m["vorige"] / pid, ignore_errors=True)
    s = staat(con)
    s.pop(pid, None)
    zet_staat(con, s)


def zet_terug(con: sqlite3.Connection, basis: Path, pid: str) -> dict:
    m = mappen(basis)
    oud = m["vorige"] / pid
    if not ID_RE.match(pid) or not oud.exists():
        raise PluginFout("Er is geen vorige versie om terug te zetten.")
    nu = m["plugins"] / pid
    wissel = m["vorige"] / f"{pid}.wissel"
    if nu.exists():
        shutil.move(str(nu), str(wissel))
    shutil.move(str(oud), str(nu))
    if wissel.exists():
        shutil.move(str(wissel), str(oud))
    man, _, _ = controleer(nu)
    s = staat(con)
    if pid in s:
        s[pid]["versie"] = man.get("versie")
        s[pid]["geverifieerd"] = False   # de vorige versie is niet meer die uit de index
        s[pid]["sha256"] = ""
        zet_staat(con, s)
    return man


def _een_thema_aan(s: dict, pid: str, basis: Path) -> None:
    for andere, info in s.items():
        if andere != pid and info.get("aan") and _manifest(basis, andere).get("soort") == "thema":
            info["aan"] = False


def zet_aan(con: sqlite3.Connection, basis: Path, pid: str, aan: bool) -> None:
    s = staat(con)
    if pid not in s and not (mappen(basis)["ontwikkel"] / pid).exists():
        raise PluginFout("Onbekende plugin.")
    if aan and s.get(pid, {}).get("geblokkeerd"):
        raise PluginFout("Deze plugin is door Collegio uitgezet, omdat er een probleem mee is gemeld.")
    s.setdefault(pid, {"instellingen": {}, "bron": "ontwikkel"})["aan"] = bool(aan)
    if aan and _manifest(basis, pid).get("soort") == "thema":
        _een_thema_aan(s, pid, basis)
    zet_staat(con, s)


def zet_instellingen(con: sqlite3.Connection, basis: Path, pid: str, waarden: dict) -> dict:
    man = _manifest(basis, pid)
    if not man:
        raise PluginFout("Onbekende plugin.")
    def_ = {d["sleutel"]: d for d in man.get("instellingen", []) or []}
    s = staat(con)
    huidig = s.setdefault(pid, {"aan": True, "bron": "ontwikkel"}).setdefault("instellingen", {})
    for k, v in waarden.items():
        d = def_.get(k)
        if not d:
            continue
        if d["type"] == "schakelaar":
            v = bool(v)
        elif d["type"] in ("getal", "bereik"):
            try:
                v = float(v)
            except (TypeError, ValueError):
                raise PluginFout(f"{d['label']}: vul een getal in.") from None
            if d["type"] == "bereik" and not float(d["min"]) <= v <= float(d["max"]):
                raise PluginFout(f"{d['label']}: kies een waarde tussen {d['min']} en {d['max']}.")
        elif d["type"] == "kleur":
            v = str(v)
            if not HEX_RE.match(v):
                raise PluginFout(f"{d['label']}: kies een geldige kleur.")
        elif d["type"] == "keuze":
            opties = [str(o) if not isinstance(o, dict) else str(o.get("waarde")) for o in d.get("opties", [])]
            if str(v) not in opties:
                raise PluginFout(f"{d['label']}: kies een van de opties.")
        else:
            v = str(v)[:8000 if d["type"] == "tekstvak" else 2000]
            if d["type"] == "url" and v and not re.match(r"^https?://", v):
                raise PluginFout(f"{d['label']}: vul een adres in dat met https:// begint.")
        huidig[k] = v
    zet_staat(con, s)
    return huidig


# ------------------------------------------------------------------ overzicht
def _map_van(basis: Path, pid: str) -> Path | None:
    m = mappen(basis)
    for p in (m["ontwikkel"] / pid, m["plugins"] / pid):
        if (p / "plugin.json").exists():
            return p
    return None


def _manifest(basis: Path, pid: str) -> dict:
    p = _map_van(basis, pid)
    if not p:
        return {}
    try:
        return json.loads((p / "plugin.json").read_text(encoding="utf-8"))
    except ValueError:
        return {}


def _controleer_indeling(ind, dash_panelen: set, schakelaars: set) -> list[str]:
    if ind is None:
        return []
    if ind == {"vrij": True}:
        return []   # de student deelt zelf in, via het paneel van de plugin (recht 'indeling')
    if not isinstance(ind, dict) or set(ind) - {"dashboard", "menu", "zijbalk", "bovenbalk", "als"}:
        return ["indeling mag alleen 'dashboard', 'menu', 'zijbalk', 'bovenbalk' en 'als' bevatten, of {\"vrij\": true} zijn."]
    f = []
    if ind.get("als") is not None and ind["als"] not in schakelaars:
        f.append("indeling.als moet de sleutel van een schakelaar-instelling zijn.")
    namen = DASH_BLOKKEN | {x if "/" in x else f"paneel:{x}" for x in dash_panelen}
    namen_vrij = lambda xs: all(isinstance(x, str) and (x in namen or re.fullmatch(r"paneel:[\w.-]+/[\w-]+", x)) for x in xs)  # noqa: E731
    getal = lambda v, lo, hi: isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi  # noqa: E731
    d = ind.get("dashboard")
    if d is not None:
        sleutels = {"verberg", "volgorde", "zone", "kolommen", "raster", "breedte", "hoogte", "afstand", "paginabreedte"}
        if not isinstance(d, dict) or set(d) - sleutels:
            f.append(f"indeling.dashboard mag alleen {', '.join(sorted(sleutels))} bevatten.")
        else:
            v = d.get("verberg", [])
            if not isinstance(v, list) or not namen_vrij(v) or "aandacht" in v:
                f.append(f"indeling.dashboard.verberg: kies uit {', '.join(sorted(DASH_VERBERGBAAR))} of je eigen panelen. Het blok 'aandacht' blijft altijd zichtbaar.")
            vo = d.get("volgorde", [])
            if not isinstance(vo, list) or not namen_vrij(vo) or len(set(vo)) != len(vo):
                f.append(f"indeling.dashboard.volgorde: noem elk blok hooguit één keer, uit {', '.join(sorted(namen))}.")
            z = d.get("zone", {})
            if not isinstance(z, dict) or not namen_vrij(z) or set(map(str, z.values())) - DASH_ZONES:
                f.append(f"indeling.dashboard.zone: koppel blokken aan {', '.join(sorted(DASH_ZONES))}.")
            if d.get("kolommen") not in (None, 1, 2):
                f.append("indeling.dashboard.kolommen moet 1 of 2 zijn.")
            if d.get("raster") not in (None, True, False):
                f.append("indeling.dashboard.raster moet true of false zijn.")
            br = d.get("breedte", {})
            if not isinstance(br, dict) or not namen_vrij(br) or not all(isinstance(x, int) and getal(x, 1, 12) for x in br.values()):
                f.append("indeling.dashboard.breedte: geef per blok een breedte van 1 tot 12 kolommen.")
            h = d.get("hoogte", {})
            if not isinstance(h, dict) or not namen_vrij(h) or not all(getal(x, 80, 900) for x in h.values()):
                f.append("indeling.dashboard.hoogte: geef per paneel een hoogte van 80 tot 900 pixels.")
            if d.get("afstand") is not None and not getal(d["afstand"], 4, 48):
                f.append("indeling.dashboard.afstand moet tussen 4 en 48 pixels liggen.")
            if d.get("paginabreedte") not in (None, *PAGINABREEDTES):
                f.append(f"indeling.dashboard.paginabreedte: kies uit {', '.join(sorted(PAGINABREEDTES))}.")
    mn = ind.get("menu")
    if mn is not None:
        if not isinstance(mn, dict) or set(mn) - {"verberg", "volgorde", "panelen", "vakken"}:
            f.append("indeling.menu mag alleen 'verberg', 'volgorde', 'panelen' en 'vakken' bevatten.")
        else:
            if not isinstance(mn.get("verberg", []), list) or set(mn.get("verberg", [])) - MENU_VERBERGBAAR:
                f.append(f"indeling.menu.verberg: kies uit {', '.join(sorted(MENU_VERBERGBAAR))}. Plugins en Instellingen blijven altijd zichtbaar.")
            vo = mn.get("volgorde", [])
            if not isinstance(vo, list) or set(vo) - MENU_VOLGORDE or len(set(vo)) != len(vo):
                f.append(f"indeling.menu.volgorde: kies uit {', '.join(sorted(MENU_VOLGORDE))}, elk hooguit één keer.")
            if mn.get("panelen") not in (None, *MENU_PANELEN):
                f.append("indeling.menu.panelen moet 'pictogrammen' of 'lijst' zijn.")
            if mn.get("vakken") not in (None, *MENU_VAKKEN):
                f.append("indeling.menu.vakken moet 'lijst' of 'compact' zijn.")
    zb = ind.get("zijbalk")
    if zb is not None:
        if not isinstance(zb, dict) or set(zb) - {"kant", "breedte", "ingeklapt"}:
            f.append("indeling.zijbalk mag alleen 'kant', 'breedte' en 'ingeklapt' bevatten.")
        else:
            if zb.get("kant") not in (None, "links", "rechts"):
                f.append("indeling.zijbalk.kant moet 'links' of 'rechts' zijn.")
            if zb.get("breedte") is not None and not getal(zb["breedte"], 180, 360):
                f.append("indeling.zijbalk.breedte moet tussen 180 en 360 pixels liggen.")
            if zb.get("ingeklapt") not in (None, True, False):
                f.append("indeling.zijbalk.ingeklapt moet true of false zijn.")
    bb = ind.get("bovenbalk")
    if bb is not None:
        if not isinstance(bb, dict) or set(bb) - {"zoeken"} or bb.get("zoeken") not in (None, "links", "midden", "rechts"):
            f.append("indeling.bovenbalk mag alleen 'zoeken' bevatten: 'links', 'midden' of 'rechts'.")
    return f


def lijst(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> list[dict]:
    """Alle geïnstalleerde (en, in de ontwikkelaarsmodus, eigen) plugins met hun staat."""
    m = mappen(basis)
    s = staat(con)
    uit = []
    mappen_ = [(p, "geinstalleerd") for p in sorted(m["plugins"].iterdir()) if p.is_dir() and not p.name.startswith("_")]
    if ontwikkelaar:
        mappen_ += [(p, "ontwikkel") for p in sorted(m["ontwikkel"].iterdir()) if p.is_dir()]
    for p, waar in mappen_:
        man, fouten, waarsch = controleer(p)
        pid = man.get("id") or p.name
        info = s.get(pid, {})
        code = bool(man.get("code"))
        uit.append({
            "id": pid, "map": str(p), "waar": waar, "naam": man.get("naam", p.name), "versie": man.get("versie", "?"),
            "soort": man.get("soort", "?"), "beschrijving": man.get("beschrijving", ""), "maker": man.get("maker", {}),
            "rechten": [{"recht": r, "uitleg": RECHTEN.get(r, r)} for r in _zichtbare_rechten(man)],
            "bron": info.get("bron", "ontwikkel" if waar == "ontwikkel" else "bestand"),
            "privacy": man.get("privacy", {}), "code": code, "aan": info.get("aan", waar == "ontwikkel"),
            "geverifieerd": bool(info.get("geverifieerd")), "instellingen": man.get("instellingen", []) or [],
            "geblokkeerd": bool(info.get("geblokkeerd")),
            "waarden": waarden(man, info), "plek": man.get("plek", "plugins"),
            "panelen": [{"id": x.get("id"), "titel": x.get("titel")} for x in man.get("panelen", []) or [] if isinstance(x, dict)],
            "kaarten": len(man.get("kaarten", []) or []),
            "indeling": bool(man.get("indeling")) or any(isinstance(x, dict) and x.get("plek") == "dashboard" for x in man.get("panelen", []) or []),
            "fouten": fouten, "waarschuwingen": waarsch, "vorige": (m["vorige"] / pid).exists(),
            "icoon": f"/plugin-bestand/{pid}/{man['icoon']}" if man.get("icoon") else None,
            "sjablonen": [x.get("naam") for x in man.get("sjablonen", []) or []],
            "sjabloon_teksten": [{"naam": _schoon_sjabloon(x.get("naam", "")), "tekst": _schoon_sjabloon(x.get("tekst", "")),
                                  "als": x.get("als")} for x in (man.get("sjablonen", []) or [])[:20] if isinstance(x, dict)],
            "talen": bool(man.get("talen")), "vrije_indeling": man.get("indeling") == {"vrij": True},
            "laadfout": LAADFOUTEN.get(pid),
        })
    return uit


def actieve_manifesten(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> list[tuple[dict, Path, dict]]:
    """(manifest, map, staat) van plugins die aan staan en geen fouten hebben."""
    m = mappen(basis)
    s = staat(con)
    uit = []
    kandidaten = [p for p in m["plugins"].iterdir() if p.is_dir() and not p.name.startswith("_")]
    if ontwikkelaar:
        kandidaten += [p for p in m["ontwikkel"].iterdir() if p.is_dir()]
    gezien = set()
    for p in sorted(kandidaten, key=lambda x: x.parent != m["ontwikkel"]):   # ontwikkelversie gaat voor
        man, fouten, _ = controleer(p)
        pid = man.get("id")
        if fouten or not pid or pid in gezien:
            continue
        info = s.get(pid, {"aan": p.parent == m["ontwikkel"]})
        if info.get("aan", True):
            gezien.add(pid)
            uit.append((man, p, info))
    return uit


# ------------------------------------------------------------------ thema's en sjablonen
def thema_css(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> str:
    actief = actieve_manifesten(con, basis, ontwikkelaar)
    extra = []
    for man, _, info in actief:   # instellingen van plugins (ook van het thema zelf) gaan over het thema heen
        c = instellingen_css(man, info)
        if c:
            extra.append(f"/* instellingen: {man['naam']} */\n{c}")
    return _alleen_thema_css(actief) + "\n".join(extra) + ("\n" if extra else "")


def _alleen_thema_css(actief: list) -> str:
    for man, p, _ in actief:
        t = man.get("thema")
        if man.get("soort") != "thema" or not t:
            continue
        regels = [f"/* thema: {man['naam']} ({man['id']} {man['versie']}) */"]
        kleuren = "; ".join(f"--{k}: {v}" for k, v in (t.get("kleuren") or {}).items())
        if kleuren:
            regels.append(f":root {{ {kleuren}; }}")
        if t.get("donker"):
            regels.append(":root { color-scheme: dark; }")
        if t.get("css"):
            css = (p / t["css"]).read_text(encoding="utf-8", errors="replace")
            if not controleer_css(css):
                # relatieve url()'s wijzen naar de pluginmap
                css = re.sub(r"url\(\s*(['\"]?)\.?/?([\w\-./]+)\1\s*\)", lambda mm: f"url(/plugin-bestand/{man['id']}/{mm.group(2)})", css)
                regels.append(css)
        return "\n".join(regels) + "\n"
    return "/* geen thema-plugin actief */\n"


SJABLOON_MAX = 8000          # per sjabloon
SJABLOON_TOTAAL = 12000      # alle sjablonen van één plugin samen, zoals Claude ze krijgt
_ONZICHTBAAR = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def _schoon_sjabloon(t: str) -> str:
    """Geen verborgen tekens (zoals tekst die van richting wisselt of onzichtbaar is): wat Claude leest, ziet de student ook."""
    return _ONZICHTBAAR.sub("", str(t)).strip()


def sjablonen(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> list[dict]:
    uit = []
    for man, _, info in actieve_manifesten(con, basis, ontwikkelaar):
        w = waarden(man, info)
        over = SJABLOON_TOTAAL
        for s in (man.get("sjablonen", []) or [])[:20]:
            if s.get("als") and not w.get(s["als"]):
                continue
            tekst = _schoon_sjabloon(_invullen(s["tekst"], w))[:max(0, over)]
            over -= len(tekst)
            if tekst:
                uit.append({"plugin": man["naam"], "naam": _schoon_sjabloon(s["naam"])[:80], "tekst": tekst,
                            "wanneer": _schoon_sjabloon(s.get("wanneer", ""))[:200]})
    return uit


def kaarten(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> list[dict]:
    """Dashboardkaarten van plugins. Tekst, geen HTML; {{sleutel}} = instelling, {{vandaag.open}} e.d. vult het dashboard."""
    uit = []
    for man, _, info in actieve_manifesten(con, basis, ontwikkelaar):
        w = waarden(man, info)
        for k in (man.get("kaarten", []) or [])[:3]:
            if k.get("als") and not w.get(k["als"]):
                continue
            knop = k.get("knop") or None
            if knop and str(knop.get("naar", "")).startswith("paneel:"):
                knop = {**knop, "naar": f"paneel:{man['id']}/{knop['naar'][7:]}"}
            uit.append({"plugin": man["naam"], "id": man["id"], "titel": _invullen(k["titel"], w),
                        "tekst": _invullen(k["tekst"], w), "knop": knop})
    return uit


def panelen(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> list[dict]:
    uit = []
    for man, _, _ in actieve_manifesten(con, basis, ontwikkelaar):
        for pn in man.get("panelen", []) or []:
            uit.append({"plugin": man["id"], "plugin_naam": man["naam"], "id": pn["id"], "titel": pn["titel"],
                        "plek": pn.get("plek", "plugin"), "bestand": pn["bestand"], "rechten": man.get("rechten", []) or [],
                        "hoogte": pn.get("hoogte", 240)})
    return uit


def dash_panelen_actief(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> list[str]:
    return [f"paneel:{man['id']}/{pn['id']}" for man, _, _ in actieve_manifesten(con, basis, ontwikkelaar)
            for pn in man.get("panelen", []) or [] if pn.get("plek") == "dashboard"]


def zet_vrije_indeling(con: sqlite3.Connection, basis: Path, pid: str, ind: dict, ontwikkelaar: bool = False) -> dict:
    """Bewaart de indeling die de student zelf maakte in het paneel van een plugin met een vrije indeling."""
    man = _manifest(basis, pid)
    if man.get("indeling") != {"vrij": True} or "indeling" not in (man.get("rechten") or []):
        raise PluginFout("Deze plugin mag de indeling niet aanpassen.")
    ind = {k: v for k, v in (ind or {}).items() if k in ("dashboard", "menu", "zijbalk", "bovenbalk")}
    fouten = _controleer_indeling(ind, set(dash_panelen_actief(con, basis, ontwikkelaar)), set())
    if fouten:
        raise PluginFout(" ".join(fouten))
    s = staat(con)
    if pid not in s:
        raise PluginFout("Deze plugin is niet geïnstalleerd.")
    s[pid]["indeling_vrij"] = ind
    zet_staat(con, s)
    return ind


# ------------------------------------------------------------------ eigen opslag voor plugins (1.3)
OPSLAG_MAX = 2**20


def _opslag_pad(basis: Path, pid: str) -> Path:
    if not ID_RE.match(pid):
        raise PluginFout("Ongeldige plugin.")
    return mappen(basis)["data"] / f"{pid}.json"


def lees_opslag(basis: Path, pid: str) -> dict:
    p = _opslag_pad(basis, pid)
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, ValueError):
        return {}


def bewaar_opslag(basis: Path, pid: str, sleutel: str, waarde) -> None:
    """Een plugin bewaart hier zijn eigen gegevens (bijvoorbeeld notities). Alleen op deze computer, max. 1 MB."""
    if not isinstance(sleutel, str) or not 0 < len(sleutel) <= 64:
        raise PluginFout("Een sleutel is een tekst van 1 tot 64 tekens.")
    d = lees_opslag(basis, pid)
    if waarde is None:
        d.pop(sleutel, None)
    else:
        d[sleutel] = waarde
    ruw = json.dumps(d, ensure_ascii=False)
    if len(ruw.encode("utf-8")) > OPSLAG_MAX:
        raise PluginFout("De opslag van deze plugin is vol (max. 1 MB).")
    p = _opslag_pad(basis, pid)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(ruw, encoding="utf-8")
    tmp.replace(p)


def vertaling(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> dict:
    """De gekozen taal uit een taalplugin, met de teksten van de terugvaltaal eronder. Zonder taalplugin: Nederlands."""
    for man, map_, info in actieve_manifesten(con, basis, ontwikkelaar):
        talen = {t["code"]: t for t in man.get("talen", []) or [] if isinstance(t, dict) and t.get("code")}
        if not talen:
            continue
        w = waarden(man, info)
        code = str(w.get("taal") or "nl")
        if code not in talen:
            return {"code": "nl"}

        def lees(c):
            try:
                return json.loads((map_ / talen[c]["bestand"]).read_text(encoding="utf-8"))
            except (OSError, ValueError, KeyError):
                return {}
        teksten = {}
        terug = str(w.get("terugval") or "")
        if terug in talen and terug != code:
            teksten.update(lees(terug))
        teksten.update(lees(code))
        return {"code": code, "naam": talen[code]["naam"], "richting": talen[code].get("richting", "ltr"),
                "plugin": man["id"], "teksten": teksten}
    return {"code": "nl"}


# Namen waarmee Claude de taal van een samenvatting meekrijgt
_TAALNAMEN = {"nl": "Nederlands", "en": "Engels", "de": "Duits", "fr": "Frans", "es": "Spaans", "pt": "Portugees",
              "it": "Italiaans", "ru": "Russisch", "zh": "Chinees (vereenvoudigd)", "hi": "Hindi", "ar": "Arabisch",
              "bn": "Bengaals", "id": "Indonesisch", "ja": "Japans", "tr": "Turks", "pl": "Pools"}


def samenvattingstaal(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> dict:
    """De taal waarin Claude samenvattingen schrijft. Standaard die van de app; een taalplugin kan hem apart laten kiezen
    met de instelling 'samenvatting' ('app' of een taalcode)."""
    for man, _, info in actieve_manifesten(con, basis, ontwikkelaar):
        talen = {t["code"]: t for t in man.get("talen", []) or [] if isinstance(t, dict) and t.get("code")}
        if not talen:
            continue
        w = waarden(man, info)
        keuze = str(w.get("samenvatting") or "app")
        code = str(w.get("taal") or "nl") if keuze == "app" else keuze
        if code != "nl" and code not in talen:
            code = "nl"
        return {"code": code, "naam": _TAALNAMEN.get(code, talen.get(code, {}).get("naam", code))}
    return {"code": "nl", "naam": "Nederlands"}


def pakket_actief(con: sqlite3.Connection, basis: Path, pid: str = RECHTEN_PAKKET) -> bool:
    try:
        return any(man.get("id") == pid for man, _, _ in actieve_manifesten(con, basis))
    except Exception:  # noqa: BLE001
        return False


def markering_namen(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> dict:
    """Namen van de markeerkleuren in de lezer. Neutraal, tenzij een plugin (zoals Rechten) ze aanpast."""
    namen = {"geel": "Belangrijk", "groen": "Definitie / kernbegrip", "blauw": "Bron / verwijzing", "roze": "Snap ik niet"}
    for man, _, _ in actieve_manifesten(con, basis, ontwikkelaar):
        namen.update({k: v.strip() for k, v in (man.get("markeringen") or {}).items() if k in MARKERING_KLEUREN})
    return namen


def meegeleverd() -> list[dict]:
    """Pakketten die bij Collegio zitten en zonder internet te installeren zijn."""
    uit = []
    for p in sorted(PAKKETTEN_MAP.iterdir()) if PAKKETTEN_MAP.exists() else []:
        man, fouten, _ = controleer(p)
        if not fouten:
            uit.append({"id": man["id"], "naam": man["naam"], "versie": man["versie"], "beschrijving": man.get("beschrijving", ""),
                        "rechten": [{"recht": r, "uitleg": RECHTEN.get(r, r)} for r in man.get("rechten", []) or []],
                        "privacy": man.get("privacy", {}), "pad": p})
    return uit


def installeer_meegeleverd(con: sqlite3.Connection, basis: Path, pid: str) -> dict:
    p = next((x["pad"] for x in meegeleverd() if x["id"] == pid), None)
    if not p:
        raise PluginFout("Dit pakket zit niet bij deze versie van Collegio.")
    return installeer_pakket(con, basis, pak_in(p), bron="meegeleverd", geverifieerd=True)


def heeft_rechtenmateriaal(con: sqlite3.Connection) -> bool:
    """Voor de overstap: wie al met rechtenstof werkt, krijgt het pakket Rechten vanzelf."""
    vragen = ["SELECT 1 FROM arresten LIMIT 1", "SELECT 1 FROM oefenstukken WHERE soort = 'zaak' LIMIT 1",
              "SELECT 1 FROM samenvattingen WHERE sleutel = 'Jurisprudentie' LIMIT 1",
              "SELECT 1 FROM slides WHERE tekst LIKE '%ECLI:%' LIMIT 1", "SELECT 1 FROM vakken WHERE naam LIKE '%recht%' LIMIT 1", "SELECT 1 FROM segmenten WHERE tekst LIKE '%arrest%' LIMIT 1"]
    for q in vragen:
        try:
            if con.execute(q).fetchone():
                return True
        except sqlite3.Error:
            continue
    return False


def indeling(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool = False) -> dict:
    """Samengevoegde indeling van alle actieve plugins. Verbergen telt op; voor de rest wint de laatst geladen plugin.
    Zet je de plugin uit, dan is alles weer zoals het was."""
    uit = {"dashboard": {"verberg": [], "volgorde": [], "zone": {}, "kolommen": None, "raster": False, "breedte": {},
                         "hoogte": {}, "afstand": None, "paginabreedte": None},
           "menu": {"verberg": [], "volgorde": [], "panelen": "pictogrammen", "vakken": "lijst"},
           "zijbalk": {"kant": "links", "breedte": None, "ingeklapt": None}, "bovenbalk": {"zoeken": "rechts"},
           "panelen": [], "door": []}
    for man, _, info in actieve_manifesten(con, basis, ontwikkelaar):
        dash_panelen = [pn for pn in man.get("panelen", []) or [] if pn.get("plek") == "dashboard"]
        for pn in dash_panelen:
            uit["panelen"].append({"naam": f"paneel:{man['id']}/{pn['id']}", "plugin": man["id"], "id": pn["id"],
                                   "titel": pn["titel"], "hoogte": pn.get("hoogte", 240)})
        ind = man.get("indeling")
        if ind == {"vrij": True}:
            ind = info.get("indeling_vrij") or {}
        if not ind or (ind.get("als") and not waarden(man, info).get(ind["als"])):
            if dash_panelen:
                uit["door"].append(man["naam"])
            continue
        uit["door"].append(man["naam"])
        eigen = lambda n: f"paneel:{man['id']}/{n[7:]}" if n.startswith("paneel:") and "/" not in n else n   # noqa: E731
        d, mn = ind.get("dashboard") or {}, ind.get("menu") or {}
        D = uit["dashboard"]
        D["verberg"] = sorted(set(D["verberg"]) | {eigen(n) for n in d.get("verberg", [])})
        if d.get("volgorde"):
            D["volgorde"] = [eigen(n) for n in d["volgorde"]]
        D["zone"].update({eigen(k): v for k, v in (d.get("zone") or {}).items()})
        D["breedte"].update({eigen(k): v for k, v in (d.get("breedte") or {}).items()})
        D["hoogte"].update({eigen(k): v for k, v in (d.get("hoogte") or {}).items()})
        for k in ("kolommen", "afstand", "paginabreedte"):
            if d.get(k) is not None:
                D[k] = d[k]
        if "raster" in d:
            D["raster"] = bool(d["raster"])
        uit["menu"]["verberg"] = sorted(set(uit["menu"]["verberg"]) | set(mn.get("verberg", [])))
        if mn.get("volgorde"):
            uit["menu"]["volgorde"] = list(mn["volgorde"])
        for k in ("panelen", "vakken"):
            if mn.get(k):
                uit["menu"][k] = mn[k]
        for k, v in (ind.get("zijbalk") or {}).items():
            if v is not None:
                uit["zijbalk"][k] = v
        if (ind.get("bovenbalk") or {}).get("zoeken"):
            uit["bovenbalk"]["zoeken"] = ind["bovenbalk"]["zoeken"]
    return uit


def _zichtbare_rechten(man: dict) -> list[str]:
    """De rechten uit het manifest, plus wat de plugin feitelijk doet maar niet noemde (zoals schrijfwensen aan Claude)."""
    r = [x for x in man.get("rechten", []) or [] if isinstance(x, str)]
    if man.get("sjablonen") and "schrijfwensen" not in r:
        r.append("schrijfwensen")
    return r


def binnen(map_: Path, doel: Path) -> bool:
    """Ligt doel echt in map_? Ook een map met een langere naam (x-iets naast x) telt niet als binnen."""
    try:
        doel.resolve().relative_to(map_.resolve())
        return True
    except ValueError:
        return False


def plugin_bestand(basis: Path, pid: str, rel: str) -> Path | None:
    """Een bestand uit een pluginmap (icoon, afbeelding, lettertype), veilig binnen die map."""
    p = _map_van(basis, pid)
    if not p or Path(rel).suffix.lower() not in {".png", ".jpg", ".jpeg", ".svg", ".webp", ".woff2", ".css", ".js"}:
        return None
    doel = (p / rel).resolve()
    return doel if binnen(p, doel) and doel.is_file() else None


# ------------------------------------------------------------------ gebeurtenissen en code
LUISTERAARS: dict[str, list[tuple[str, Callable]]] = {}
CLAUDE_TOOLS: list[tuple[str, Callable]] = []
LAADFOUTEN: dict[str, str] = {}
VEILIGE_MODUS = {"app": False, "claude": False}
FOUTTELLER: dict[str, int] = {}
_SLOT = threading.Lock()


class PluginAPI:
    """Wat een code-plugin in registreer(collegio) krijgt. Klein gehouden: alles wat erin zit moet stabiel blijven."""

    def __init__(self, man: dict, map_: Path, basis: Path, instellingen: dict, meld: Callable[[str], None],
                 log: Callable[[str], None], context: str):
        self.id = man["id"]
        self.naam = man["naam"]
        self.versie = man["versie"]
        self.api_versie = COLLEGIO_API
        self.context = context            # "app" of "claude"
        self.map = map_                   # de pluginmap (alleen lezen)
        self.data_map = mappen(basis)["data"] / man["id"]
        self.data_map.mkdir(parents=True, exist_ok=True)
        self._instellingen = instellingen
        self._rechten = set(man.get("rechten", []) or [])
        self._meld = meld
        self._log = log

    def instelling(self, sleutel: str, standaard=None):
        return self._instellingen.get(sleutel, standaard)

    def log(self, tekst: str) -> None:
        self._log(f"[{self.naam}] {tekst}")

    def melding(self, tekst: str) -> None:
        if "meldingen" not in self._rechten:
            raise PermissionError("Deze plugin heeft het recht 'meldingen' niet.")
        self._meld(f"{tekst}")

    def bij(self, gebeurtenis: str, functie: Callable) -> None:
        if gebeurtenis not in GEBEURTENISSEN:
            raise ValueError(f"Onbekende gebeurtenis '{gebeurtenis}'. Kies uit: {', '.join(GEBEURTENISSEN)}")
        LUISTERAARS.setdefault(gebeurtenis, []).append((self.id, functie))

    def claude_tool(self, functie: Callable) -> Callable:
        """Decorator: maakt een functie beschikbaar als gereedschap voor Claude (vereist het recht 'claude')."""
        if "claude" not in self._rechten:
            raise PermissionError("Deze plugin heeft het recht 'claude' niet.")
        CLAUDE_TOOLS.append((self.id, functie))
        return functie


def laad_code(con: sqlite3.Connection, basis: Path, ontwikkelaar: bool, meld: Callable[[str], None],
              log: Callable[[str], None] = print, context: str = "app") -> list[str]:
    """Laadt code-plugins. Met een vangnet: als het laden de vorige keer crashte, start de app in veilige modus."""
    with _SLOT:
        LUISTERAARS.clear()
        CLAUDE_TOOLS.clear()
        LAADFOUTEN.clear()
    marker = mappen(basis)["plugins"] / f".laden-{context}"
    if marker.exists():
        VEILIGE_MODUS[context] = True
        log("Veilige modus: de vorige keer liep Collegio vast tijdens het laden van plugins. Code-plugins zijn overgeslagen.")
        marker.unlink(missing_ok=True)
        return ["veilige_modus"]
    marker.write_text(time.strftime("%Y-%m-%d %H:%M:%S"), encoding="utf-8")
    geladen = []
    try:
        for man, p, info in actieve_manifesten(con, basis, ontwikkelaar):
            if not man.get("code"):
                continue
            eigen = p.parent == mappen(basis)["ontwikkel"]
            if not ((eigen and ontwikkelaar) or (info.get("geverifieerd") and info.get("sha256"))):
                LAADFOUTEN[man["id"]] = "Niet geladen: niet geverifieerd."
                continue
            try:
                naam = "collegio_plugin_" + re.sub(r"\W", "_", man["id"])
                spec = importlib.util.spec_from_file_location(naam, p / man["code"])
                mod = importlib.util.module_from_spec(spec)
                sys.modules[naam] = mod
                spec.loader.exec_module(mod)
                mod.registreer(PluginAPI(man, p, basis, info.get("instellingen", {}), meld, log, context))
                geladen.append(man["id"])
            except Exception as e:  # noqa: BLE001 - een plugin mag Collegio nooit laten vallen
                LAADFOUTEN[man["id"]] = f"{type(e).__name__}: {e}"
                log(f"Plugin {man['id']} kon niet laden: {e}\n{traceback.format_exc(limit=3)}")
    finally:
        marker.unlink(missing_ok=True)
    return geladen


def veilige_modus_actief(context: str = "app") -> bool:
    return VEILIGE_MODUS.get(context, False)


LOGBOEK: list[dict] = []   # de laatste gebeurtenissen, voor het ontwikkelgereedschap


def gebeurtenis(naam: str, con: sqlite3.Connection, basis: Path, meld: Callable[[str], None],
                log: Callable[[str], None] = print, ontwikkelaar: bool = False, **data) -> None:
    """Stuurt een gebeurtenis naar meldingsregels (instellingen-plugins) en luisteraars (code-plugins)."""
    LOGBOEK.append({"tijd": time.strftime("%H:%M:%S"), "naam": naam, "data": {k: str(v)[:200] for k, v in data.items()}})
    del LOGBOEK[:-100]
    try:
        for man, _, info in actieve_manifesten(con, basis, ontwikkelaar):
            w = waarden(man, info)
            for r in man.get("meldingen", []) or []:
                if r.get("bij") != naam or (r.get("als_instelling") and not w.get(r["als_instelling"])):
                    continue
                als = r.get("als") or {}
                if any(str(data.get(k)) != str(v) for k, v in als.items()):
                    continue
                try:
                    meld(str(r["tekst"]).format_map({**{k: "" for k in ("vak", "titel", "aantal")}, **data}))
                except (KeyError, ValueError, IndexError):
                    meld(str(r["tekst"]))
    except Exception as e:  # noqa: BLE001
        log(f"Meldingsregels: {e}")

    for pid, functie in list(LUISTERAARS.get(naam, [])):
        def draai(pid=pid, functie=functie):
            try:
                functie(dict(data))
            except Exception as e:  # noqa: BLE001
                FOUTTELLER[pid] = FOUTTELLER.get(pid, 0) + 1
                log(f"Plugin {pid} gaf een fout bij '{naam}': {e}")
                if FOUTTELLER[pid] >= 3:
                    LUISTERAARS[naam] = [x for x in LUISTERAARS.get(naam, []) if x[0] != pid]
                    LAADFOUTEN[pid] = "Gepauzeerd na 3 fouten; start Collegio opnieuw om het nog eens te proberen."
        threading.Thread(target=draai, daemon=True, name=f"plugin-{pid}").start()


# ------------------------------------------------------------------ ontwikkelen en publiceren
SJABLOON_MANIFEST = {
    "thema": {"thema": {"kleuren": {"accent": "#00796b", "accent-donker": "#00594f", "accent-licht": "#e0f2f1"}, "donker": False}},
    "uitbreiding": {"sjablonen": [{"naam": "Mijn samenvattingsstijl", "tekst": "Schrijf kort en puntsgewijs; begin met de kernregel en eindig met een voorbeeld."}]},
    "code": {"rechten": ["meldingen"], "code": "plugin.py"},
}
SJABLOON_CODE = '''"""Voorbeeld-plugin voor Collegio. Zie PLUGINS.md voor alles wat collegio kan."""


def registreer(collegio):
    collegio.log("Geladen!")

    def college_binnen(data):
        collegio.melding(f"Nieuw college in {data.get('vak')}: {data.get('titel')}")

    collegio.bij("college_binnen", college_binnen)
'''


def nieuwe(basis: Path, pid: str, naam: str, soort: str, maker: str) -> Path:
    if not ID_RE.match(pid):
        raise PluginFout("id moet de vorm 'maker.naam' hebben, bijv. 'jan.donker-thema'.")
    p = mappen(basis)["ontwikkel"] / pid
    if p.exists():
        raise PluginFout("Er is al een plugin met dit id in je ontwikkelmap.")
    p.mkdir(parents=True)
    man = {"id": pid, "naam": naam or pid, "versie": "0.1.0", "soort": "thema" if soort == "thema" else "uitbreiding",
           "beschrijving": "Beschrijf in één of twee zinnen wat deze plugin doet.", "maker": {"naam": maker or "Onbekend", "github": ""},
           "collegio": f">={COLLEGIO_API}", "rechten": [], "privacy": {"stuurt_naar": []}}
    man.update(json.loads(json.dumps(SJABLOON_MANIFEST.get(soort, {}))))
    (p / "plugin.json").write_text(json.dumps(man, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if soort == "code":
        (p / "plugin.py").write_text(SJABLOON_CODE, encoding="utf-8")
    (p / "LEESMIJ.md").write_text(f"# {man['naam']}\n\nWat doet deze plugin, en hoe stel je hem in?\n", encoding="utf-8")
    return p


def verhoog_versie(versie: str, stap: str = "patch") -> str:
    a, b, c = (list(_versie_tuple(versie)) + [0, 0, 0])[:3]
    return f"{a + 1}.0.0" if stap == "major" else f"{a}.{b + 1}.0" if stap == "minor" else f"{a}.{b}.{c + 1}"


def publiceer(basis: Path, pid: str, stap: str | None = "patch") -> dict:
    """Controleert, verhoogt de versie, maakt het pakket en het controlecijfer, en geeft de aanmelding voor de winkel."""
    p = mappen(basis)["ontwikkel"] / pid
    if not (p / "plugin.json").exists():
        raise PluginFout("Deze plugin staat niet in je ontwikkelmap.")
    man, fouten, waarsch = controleer(p)
    if fouten:
        raise PluginFout("Los eerst dit op:\n- " + "\n- ".join(fouten))
    if stap:
        man["versie"] = verhoog_versie(man["versie"], stap)
        (p / "plugin.json").write_text(json.dumps(man, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    data = pak_in(p)
    naam = f"{pid}-{man['versie']}.zip"
    uit = mappen(basis)["publiceren"] / naam
    uit.write_bytes(data)
    entry = {"id": pid, "naam": man["naam"], "versie": man["versie"], "soort": man["soort"],
             "beschrijving": man["beschrijving"], "maker": man["maker"], "collegio": man.get("collegio", f">={COLLEGIO_API}"),
             "rechten": man.get("rechten", []), "privacy": man.get("privacy", {}), "code": bool(man.get("code")),
             "sha256": _pakket_hash(data), "grootte": len(data),
             "download": f"https://github.com/{man['maker'].get('github') or 'JOUW-GITHUB'}/{pid}/releases/download/v{man['versie']}/{naam}"}
    return {"pakket": str(uit), "bestand": naam, "entry": entry, "waarschuwingen": waarsch}


def ontwikkel_pad(basis: Path, pid: str, rel: str) -> Path:
    """Veilig pad binnen een eigen plugin (voor Claude in de ontwikkelaarsmodus)."""
    if not ID_RE.match(pid):
        raise PluginFout("Ongeldig plugin-id.")
    p = (mappen(basis)["ontwikkel"] / pid).resolve()
    doel = (p / rel).resolve()
    if not str(doel).startswith(str(p) + ("\\" if sys.platform == "win32" else "/")) and doel != p:
        raise PluginFout("Dat pad ligt buiten de plugin.")
    if doel.suffix.lower() not in TOEGESTANE_BESTANDEN - {".png", ".jpg", ".jpeg", ".webp", ".woff2"}:
        raise PluginFout("Alleen .json, .py, .css, .md, .txt en .svg kunnen zo bewerkt worden.")
    return doel


# ------------------------------------------------------------------ winkel
WINKEL_STANDAARD = "https://collegio-app.github.io/collegio-plugins/index.json"
_WINKEL_CACHE: dict = {}


def winkel_url(cfg) -> str:
    return str(((cfg.extra or {}).get("plugins") or {}).get("winkel", WINKEL_STANDAARD))


def winkel_repo(cfg) -> str:
    """https://<org>.github.io/<repo>/index.json  ->  https://github.com/<org>/<repo>"""
    m = re.match(r"^https://([\w-]+)\.github\.io/([\w.-]+)/", winkel_url(cfg))
    return f"https://github.com/{m.group(1)}/{m.group(2)}" if m else ""


def bewaar_ingetrokken(con: sqlite3.Connection, namen: list) -> None:
    """Bewaart de ingetrokken ontwikkelaars (GitHub-namen) uit de ondertekende index, ook voor de koppeling met Claude."""
    con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('ingetrokken_sleutels', ?)",
                (json.dumps([x for x in namen if isinstance(x, str)]),))
    con.commit()


def ingetrokken_sleutels(con: sqlite3.Connection) -> set[str]:
    """De laatst bekende ingetrokken ontwikkelaars. Blijft gelden zonder internet en na een herstart."""
    r = con.execute("SELECT waarde FROM meta WHERE sleutel = 'ingetrokken_sleutels'").fetchone()
    return set(json.loads(r[0])) if r else set()


def winkel(cfg, vers: bool = False) -> dict:
    """De winkelindex. Alleen als de handtekening van de beheerder klopt, telt 'geverifieerd'."""
    from . import ontwikkelaar
    url = winkel_url(cfg)
    if not vers and _WINKEL_CACHE.get("url") == url and time.time() - _WINKEL_CACHE.get("tijd", 0) < 600:
        return _WINKEL_CACHE["data"]
    import requests
    try:
        r = requests.get(url, timeout=10)
        if r.status_code == 404:
            raise PluginFout("De winkel is nog niet online.")
        r.raise_for_status()
        ruw = r.content
        sig = requests.get(url + ".sig", timeout=10)
        ondertekend = sig.ok and ontwikkelaar.controleer_bytes(ruw, sig.text.strip())
        index = json.loads(ruw)
    except PluginFout:
        raise
    except Exception as e:  # noqa: BLE001
        raise PluginFout("De winkel is nog niet online, of er is geen internetverbinding.") from None
    plugins_ = []
    for p in index.get("plugins", []):
        if not isinstance(p, dict) or not ID_RE.match(str(p.get("id", ""))):
            continue
        p["geverifieerd"] = bool(ondertekend and p.get("geverifieerd"))
        p["past"] = past_bij_app(p.get("collegio", ">=1.0"))
        p["rechten_uitleg"] = [{"recht": x, "uitleg": RECHTEN.get(x, x)} for x in p.get("rechten", []) if isinstance(x, str)]
        plugins_.append(p)
    data = {"plugins": plugins_, "ondertekend": ondertekend,
            "ingetrokken": index.get("ingetrokken", []) if ondertekend else [],
            "geblokkeerd": [str(x) for x in index.get("geblokkeerd", [])] if ondertekend else [],
            "bijgewerkt": index.get("bijgewerkt")}
    _WINKEL_CACHE.update(url=url, tijd=time.time(), data=data)
    if ondertekend:   # een index zonder geldige handtekening mag de bekende lijst nooit wissen
        from . import db
        c = db.verbind(cfg.db_pad)
        try:
            bewaar_ingetrokken(c, data["ingetrokken"])
        finally:
            c.close()
    return data


def is_geblokkeerd(pid: str, versie: str, geblokkeerd: list[str]) -> bool:
    """'id' blokkeert alle versies, 'id@1.2.0' alleen die versie."""
    return pid in geblokkeerd or f"{pid}@{versie}" in geblokkeerd


def pas_blokkades_toe(con: sqlite3.Connection, basis: Path, geblokkeerd: list[str]) -> list[str]:
    """Noodrem: plugins die de beheerder in de ondertekende index blokkeert, gaan hier meteen uit."""
    if not geblokkeerd:
        return []
    s = staat(con)
    uitgezet = []
    for pid, info in s.items():
        if is_geblokkeerd(pid, str(info.get("versie", "")), geblokkeerd) and not info.get("geblokkeerd"):
            info["aan"] = False
            info["geblokkeerd"] = True
            uitgezet.append(_manifest(basis, pid).get("naam", pid))
    if uitgezet:
        zet_staat(con, s)
    return uitgezet


def installeer_uit_winkel(con: sqlite3.Connection, cfg, pid: str, mag_code: bool) -> dict:
    import requests
    w = winkel(cfg, vers=True)
    p = next((x for x in w["plugins"] if x["id"] == pid), None)
    if not p:
        raise PluginFout("Deze plugin staat niet (meer) in de winkel.")
    if not p["past"]:
        raise PluginFout("Deze plugin is gemaakt voor een andere versie van Collegio.")
    if is_geblokkeerd(pid, str(p.get("versie", "")), w.get("geblokkeerd", [])):
        raise PluginFout("Deze plugin is door Collegio uitgezet en kan niet worden geïnstalleerd.")
    if p.get("code") and not p["geverifieerd"] and not mag_code:
        raise PluginFout("Deze plugin bevat code en is nog niet nagelezen.")
    r = requests.get(p["download"], timeout=60)
    r.raise_for_status()
    if _pakket_hash(r.content) != p.get("sha256"):
        raise PluginFout("Het gedownloade pakket komt niet overeen met de winkel (controlecijfer klopt niet). Niet geïnstalleerd.")
    return installeer_pakket(con, cfg.basis, r.content, bron="winkel", geverifieerd=p["geverifieerd"], mag_code=mag_code)

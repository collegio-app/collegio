"""Canvas: slides en opnames per module downloaden naar de inbox.

Twee manieren van inloggen:
- Browserinlog (standaard, geen token nodig): je logt één keer zelf in in een Edge-venster dat de
  app opent; zie canvas_browser.py. Daarna gebruikt Studiehulp die sessie.
- API-token (als je universiteit dat toestaat): `studiehulp canvas login`.

Weeknummer komt uit de modulenaam ('Week 3 - Wanprestatie') of de mapnaam in Bestanden.
Bestanden die al eerder gedownload zijn, worden overgeslagen.
"""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser
from urllib.parse import unquote, urlparse
import sqlite3
from pathlib import Path
from typing import Callable, Iterator

import requests

from . import db
from .veilig import onder
from .config import AUDIO_EXT, SLIDE_EXT, STANDAARD_JARGON, TOETS_EXT, TOETS_MAP, Config
from .pipeline import TOETS_RE, bepaal_week

KEYRING_DIENST = "studiehulp-canvas"


BESTAND_LINK_RE = re.compile(r"/files/(\d+)")
VIDEO_RE = re.compile(r"kennisclip|webcast|weblecture|video|clip\b|opname|college|panopto|kaltura|mediasite|yuja", re.I)


class NietIngelogd(RuntimeError):
    pass


def bewaar_token(url: str, token: str) -> None:
    import keyring
    keyring.set_password(KEYRING_DIENST, url, token)


def haal_token(url: str) -> str | None:
    try:
        import keyring
        return keyring.get_password(KEYRING_DIENST, url)
    except Exception:
        return None


class Canvas:
    def __init__(self, url: str, token: str | None = None, sessie: requests.Session | None = None):
        if not url:
            raise RuntimeError("Vul eerst het Canvas-adres in (bijv. https://canvas.eur.nl).")
        self.url = url.rstrip("/")
        self.sessie = sessie or requests.Session()
        self.sessie.headers.setdefault("User-Agent", "Studiehulp/0.2")
        if token:
            self.sessie.headers["Authorization"] = f"Bearer {token}"

    @staticmethod
    def _json(r: requests.Response):
        tekst = r.text
        if tekst.startswith("while(1);"):  # Canvas zet dit voor JSON bij inloggen via cookies
            tekst = tekst[len("while(1);"):]
        try:
            return json.loads(tekst)
        except ValueError:
            # HTML terug = doorgestuurd naar de inlogpagina
            raise NietIngelogd("Canvas vraagt om opnieuw in te loggen.")

    def get(self, pad: str, params: dict | None = None):
        r = self.sessie.get(f"{self.url}/api/v1{pad}", params=params, timeout=30)
        if r.status_code in (401, 403):
            raise NietIngelogd(f"Canvas vraagt om opnieuw in te loggen (HTTP {r.status_code}).")
        r.raise_for_status()
        return self._json(r)

    def _alle(self, pad: str, params: dict | None = None) -> Iterator[dict]:
        volgende = f"{self.url}/api/v1{pad}"
        params = {"per_page": 100, **(params or {})}
        while volgende:
            r = self.sessie.get(volgende, params=params, timeout=30)
            if r.status_code == 401:
                raise NietIngelogd("Canvas vraagt om opnieuw in te loggen.")
            if r.status_code in (403, 404):
                return  # geen toegang tot of uitgeschakeld onderdeel (bijv. Pagina's verborgen voor studenten)
            r.raise_for_status()
            data = self._json(r)
            yield from (data if isinstance(data, list) else [data])
            volgende = r.links.get("next", {}).get("url")
            params = None  # zitten al in de next-link

    def ik(self) -> dict:
        return self.get("/users/self")

    def vakken(self) -> list[dict]:
        return [v for v in self._alle("/courses", {"enrollment_state": "active"}) if v.get("name")]

    def _bestand(self, course_id: int, file_id: int) -> tuple[dict | None, int]:
        """Bestandsgegevens; valt terug op /files/:id als de map Bestanden van het vak voor studenten verborgen is."""
        status = 0
        for pad in (f"/courses/{course_id}/files/{file_id}", f"/files/{file_id}"):
            r = self.sessie.get(f"{self.url}/api/v1{pad}", timeout=30)
            if r.ok:
                data = self._json(r)
                if isinstance(data, dict) and data.get("id"):
                    return data, r.status_code
            status = r.status_code
        return None, status

    def bestanden(self, course_id: int, log: Callable[[str], None] = print) -> Iterator[tuple[str, dict]]:
        """Levert (context voor weeknummer, bestand-JSON). Eerst modules (ook bestanden waarnaar een pagina of
        link in een module verwijst), anders de map Bestanden."""
        gevonden = 0
        extern = 0
        extern_namen: list[str] = []
        gehad: set[int] = set()
        mislukt: list[str] = []

        def neem(file_id: int, context: str, titel: str):
            nonlocal gevonden
            if file_id in gehad:
                return None
            gehad.add(file_id)
            f, status = self._bestand(course_id, file_id)
            if f is None:
                mislukt.append(f"{titel[:50]} (HTTP {status})")
                return None
            gevonden += 1
            return context, f

        for module in self._alle(f"/courses/{course_id}/modules", {"include[]": "items"}):
            mnaam = module.get("name", "")
            for item in module.get("items", []):
                soort, titel = item.get("type"), item.get("title", "")
                if soort == "File" and item.get("content_id"):
                    r = neem(int(item["content_id"]), mnaam, titel)
                    if r:
                        yield r
                elif soort == "Page" and item.get("page_url"):
                    pagina = self._html(f"/courses/{course_id}/pages/{item['page_url']}") or {}
                    for fid in dict.fromkeys(int(x) for x in BESTAND_LINK_RE.findall(pagina.get("body") or "")):
                        r = neem(fid, f"{mnaam} / {titel}", titel)
                        if r:
                            yield r
                elif soort in ("ExternalTool", "ExternalUrl"):
                    url = str(item.get("external_url") or "")
                    m = BESTAND_LINK_RE.search(url)
                    if m and urlparse(url).netloc == urlparse(self.url).netloc:
                        r = neem(int(m.group(1)), mnaam, titel)
                        if r:
                            yield r
                    elif "panopto" not in url.lower():
                        extern += 1   # Panopto-video's worden apart opgehaald (kennisclips)
                        extern_namen.append(f"{titel[:50]} ({urlparse(url).netloc or '?'})")
        if mislukt:
            log(f"{len(mislukt)} bestand(en) uit de modules konden niet worden opgehaald: " + "; ".join(mislukt[:8])
                + (" …" if len(mislukt) > 8 else ""))
        if extern:
            log(f"{extern} module-item(s) verwijzen naar een ander extern platform: "
                + "; ".join(extern_namen[:8]) + (" …" if extern > 8 else ""))
        if gevonden:
            return
        mappen: dict[int, str] = {}
        for f in self._alle(f"/courses/{course_id}/files"):
            mid = f.get("folder_id")
            if mid and mid not in mappen:
                try:
                    mappen[mid] = self.get(f"/folders/{mid}").get("full_name", "")
                except Exception:
                    mappen[mid] = ""
            yield mappen.get(mid, ""), f

    def _html(self, pad: str) -> dict | None:
        """Eén Canvas-object ophalen zonder te struikelen over een losse vergrendelde pagina (403)."""
        r = self.sessie.get(f"{self.url}/api/v1{pad}", timeout=30)
        if r.status_code == 401:
            raise NietIngelogd("Canvas vraagt om opnieuw in te loggen.")
        if not r.ok:
            return None
        data = self._json(r)
        return data if isinstance(data, dict) else None

    def panopto_verwijzingen(self, course_id: int, log: Callable[[str], None] = print,
                             max_paginas: int = 300) -> list[dict]:
        """Panopto-video's (kennisclips, webcasts) die in Canvas staan: als module-item (externe tool of
        link) of ingesloten in een pagina. Geeft [{'id', 'basis', 'context', 'hint'}], zonder dubbelen.
        'context' is de modulenaam of paginatitel (voor het weeknummer), 'hint' de titel in Canvas."""
        from .panopto import panopto_ids_in
        gevonden: dict[str, dict] = {}
        zonder_id = 0

        def neem(tekst: str, context: str, hint: str) -> int:
            n = 0
            for basis, vid in panopto_ids_in(tekst):
                if vid not in gevonden:
                    gevonden[vid] = {"id": vid, "basis": basis, "context": context, "hint": hint}
                n += 1
            return n

        # Plekken met een ingesloten externe tool (LTI) waarin Canvas het video-adres niet prijsgeeft,
        # bijv. LTI 1.3-embeds met alleen een 'resource_link_lookup_uuid'. Die opent de app later in een
        # onzichtbare browser om te zien welke Panopto-video er geladen wordt.
        self.onopgelost: list[dict] = []

        def lti_zonder_video(html: str) -> bool:
            t = (html or "").lower()
            return ("external_tools/retrieve" in t or "lti" in t) and ("panopto" in t or "resource_link" in t)

        geziene_paginas: set[str] = set()
        for module in self._alle(f"/courses/{course_id}/modules", {"include[]": "items"}):
            mnaam = module.get("name", "")
            for item in module.get("items", []):
                soort, titel = item.get("type"), item.get("title", "")
                if soort in ("ExternalTool", "ExternalUrl"):
                    tekst = " ".join(str(item.get(k) or "") for k in ("external_url", "url", "html_url"))
                    if not neem(tekst, mnaam, titel) and ("panopto" in tekst.lower() or VIDEO_RE.search(f"{titel} {tekst}")):
                        zonder_id += 1
                        if soort == "ExternalTool" and item.get("html_url"):
                            self.onopgelost.append({"url": item["html_url"], "context": mnaam, "hint": titel})
                elif soort == "Page" and item.get("page_url") and len(geziene_paginas) < max_paginas:
                    geziene_paginas.add(item["page_url"])
                    pagina = self._html(f"/courses/{course_id}/pages/{item['page_url']}")
                    if pagina:
                        body = pagina.get("body") or ""
                        if not neem(body, mnaam, titel) and lti_zonder_video(body) and pagina.get("html_url"):
                            self.onopgelost.append({"url": pagina["html_url"], "context": mnaam, "hint": titel})
        # Pagina's die niet in een module staan (bijv. een overzichtspagina 'Kennisclips').
        for p in self._alle(f"/courses/{course_id}/pages", {"published": "true"}):
            url = p.get("url")
            if not url or url in geziene_paginas or len(geziene_paginas) >= max_paginas:
                continue
            geziene_paginas.add(url)
            pagina = self._html(f"/courses/{course_id}/pages/{url}")
            if pagina:
                body, t = pagina.get("body") or "", pagina.get("title", "")
                if not neem(body, t, t) and lti_zonder_video(body) and pagina.get("html_url"):
                    self.onopgelost.append({"url": pagina["html_url"], "context": t, "hint": t})
        syllabus = self._html(f"/courses/{course_id}?include[]=syllabus_body")
        if syllabus:
            neem(syllabus.get("syllabus_body") or "", "", "")
        # Aankondigingen, opdrachten en discussies: docenten zetten nieuwe kennisclips of webcasts vaak in een
        # aankondiging ("de webcast van deze week staat online") in plaats van in een module.
        for pad, params, veld in ((f"/courses/{course_id}/discussion_topics", {"only_announcements": "true"}, "message"),
                                  (f"/courses/{course_id}/discussion_topics", {}, "message"),
                                  (f"/courses/{course_id}/assignments", {}, "description")):
            try:
                for item in self._alle(pad, params):
                    t = item.get("title") or item.get("name") or ""
                    neem(item.get(veld) or "", t, t)
            except NietIngelogd:
                raise
            except Exception:
                pass
        # LTI 1.3: Canvas bewaart het adres van elke ingesloten video als 'resource link'. Studenten mogen
        # die lijst niet altijd opvragen; lukt het, dan staan de video-adressen erin.
        try:
            r = self.sessie.get(f"{self.url}/api/v1/courses/{course_id}/lti_resource_links",
                                params={"per_page": 100}, timeout=30)
            if r.ok:
                for link in (self._json(r) or []):
                    if isinstance(link, dict):
                        neem(json.dumps(link), "", "")
        except Exception:
            pass
        if zonder_id:
            log(f"{zonder_id} video-koppeling(en) in Canvas zonder zichtbaar video-adres; die worden in een "
                "onzichtbare browser geopend om de video te vinden.")
        # Plekken die toch al een gevonden video bleken te bevatten, hoeven niet meer in de browser.
        self.onopgelost = list({o["url"]: o for o in self.onopgelost}.values())
        return list(gevonden.values())

    def download(self, bestand: dict, doel: Path) -> None:
        tijdelijk = doel.with_name(doel.name + ".part")
        if hasattr(self.sessie, "download"):  # browsermodus
            self.sessie.download(bestand["url"], tijdelijk)
            tijdelijk.replace(doel)
            return
        with self.sessie.get(bestand["url"], stream=True, timeout=120) as r:
            r.raise_for_status()
            with open(tijdelijk, "wb") as f:
                for blok in r.iter_content(1 << 20):
                    f.write(blok)
        tijdelijk.replace(doel)


# ------------------------------------------------------------------ studiebronnen / jurisprudentielijsten

COLLEGEMATERIAAL_RE = re.compile(r"col+ege|ollege|slides|sheets|\bdia|webcast|kennisclip|opdracht|syllabus|handleiding|"
                                  r"rooster|toets|tentamen|antwoord|casus|oefen|uitwerking|responsie|leeswijzer|"
                                  r"planning|presentatie|powerpoint", re.I)
STUDIEBRON_RE = re.compile(r"studiebron|jurisprudentie|arrest|uitspraken|literatuur|leesstof|verplichte|"
                           r"leeswijzer|bronnen", re.I)
_JURIS_RE = re.compile(r"ECLI[:%]|rechtspraak\.nl|\bHR\s+\d{1,2}\s+\w+\s+\d{4}|\bNJ\s+\d{4}", re.I)


class _HtmlNaarTekst(HTMLParser):
    """Canvas-HTML naar leesbare tekst; links blijven zichtbaar als 'tekst (adres)', zodat ECLI-nummers
    die alleen in een link staan niet verloren gaan."""
    BLOK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "table", "ul", "ol"}

    def __init__(self, basis: str):
        super().__init__(convert_charrefs=True)
        self.basis, self.uit, self.href, self.linktekst = basis, [], None, []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag in self.BLOK:
            self.uit.append("\n")
        if tag in ("h1", "h2", "h3", "h4"):
            self.uit.append("### ")
        if tag == "li":
            self.uit.append("- ")
        if tag == "a" and a.get("href"):
            self.href, self.linktekst = a["href"], []
        if tag in ("td", "th"):
            self.uit.append(" | ")

    def handle_endtag(self, tag):
        if tag == "a" and self.href is not None:
            tekst = "".join(self.linktekst).strip()
            adres = unquote(self.href)
            if adres.startswith("/"):
                adres = self.basis + adres
            if adres and adres not in tekst and not adres.startswith(("#", "javascript:", "mailto:")):
                self.uit.append(f" ({adres})")
            self.href = None
        if tag in self.BLOK:
            self.uit.append("\n")

    def handle_data(self, data):
        if self.href is not None:
            self.linktekst.append(data)
        self.uit.append(data)

    def tekst(self) -> str:
        t = "".join(self.uit).replace("\xa0", " ")
        t = re.sub(r"[ \t]+", " ", t)
        t = re.sub(r" *\n *", "\n", t)
        return re.sub(r"\n{3,}", "\n\n", t).strip()


def html_naar_tekst(html: str, basis: str = "") -> str:
    p = _HtmlNaarTekst(basis)
    p.feed(html or "")
    p.close()
    return p.tekst()


def ecli_overzicht(tekst: str) -> str:
    """Zet elke regel met een ECLI om in één vaste vorm, 'HR 23 mei 1921, ECLI:NL:HR:1921:110 (Elektriciteit)',
    zodat de jurisprudentieherkenning naam, datum en ECLI aan elkaar koppelt, hoe de docent de lijst ook opmaakte."""
    from .materiaal import DATUM_ARREST_RE, ECLI_RE, _datum_naam
    regels, gezien = [], set()
    for regel in tekst.splitlines():
        eclis = [e.upper().rstrip(".") for e in ECLI_RE.findall(regel)]
        if len(set(eclis)) != 1 or eclis[0] in gezien:
            continue          # geen of meerdere uitspraken op één regel: niet gokken
        e = eclis[0]
        gezien.add(e)
        d = DATUM_ARREST_RE.search(regel)
        datum = _datum_naam(*d.groups()) if d else ""
        rest = re.sub(r"https?://\S+|\(\s*\)|ECLI:\S+", " ", regel)
        if d:
            rest = rest.replace(d.group(0), " ")
        rest = re.sub(r"\b(?:NJ|AB|JB|NJB|RvdW)\s+\d{4}[/,]?\s*\d*|\b(?:arrest|uitspraak|zie|link)\b", " ", rest, flags=re.I)
        delen = [x.strip(" -–•*:;,.|()") for x in re.split(r"[,:;|()–]| - ", rest)]
        naam = next((x for x in delen if 2 <= len(x) <= 70 and x[:1].isupper() and not re.fullmatch(r"[\d\s/.-]+", x)), "")
        regels.append(f"- {datum + ', ' if datum else ''}{e}{f' ({naam})' if naam else ''}")
    return "\n".join(regels)


def _is_studiebron(titel: str, tekst: str) -> bool:
    return bool(STUDIEBRON_RE.search(titel or "")) or len(_JURIS_RE.findall(tekst or "")) >= 2


def studiebronnen(cv: "Canvas", course_id: int, log: Callable[[str], None] = print) -> list[dict]:
    """Canvas-pagina's en modules met studiebronnen of jurisprudentielijsten (ECLI-nummers, links naar
    rechtspraak.nl). Geeft [{'titel', 'context', 'tekst'}]; 'context' is de modulenaam (voor de week)."""
    uit: dict[str, dict] = {}
    geziene: set[str] = set()

    def pagina_tekst(url: str) -> tuple[str, str]:
        p = cv._html(f"/courses/{course_id}/pages/{url}")
        if not p:
            return "", ""
        return p.get("title", url), html_naar_tekst(p.get("body") or "", cv.url)

    for module in cv._alle(f"/courses/{course_id}/modules", {"include[]": "items"}):
        mnaam = module.get("name", "")
        regels, ingesloten = [], []
        for item in module.get("items", []):
            soort, titel = item.get("type"), (item.get("title") or "").strip()
            if soort == "SubHeader":
                regels.append(f"\n### {titel}")
            elif soort in ("ExternalUrl", "ExternalTool"):
                regels.append(f"- {titel} ({unquote(item.get('external_url') or '')})")
            elif soort == "File":
                regels.append(f"- {titel} (bestand)")
            elif soort == "Page" and item.get("page_url"):
                ptitel, ptekst = pagina_tekst(item["page_url"])
                geziene.add(item["page_url"])
                if ptekst and _is_studiebron(f"{mnaam} {ptitel}", ptekst):
                    ingesloten.append((ptitel or titel, ptekst))
                regels.append(f"- {titel} (pagina)")
            elif titel:
                regels.append(f"- {titel}")
        lijst = "\n".join(regels).strip()
        if STUDIEBRON_RE.search(mnaam) or len(_JURIS_RE.findall(lijst)) >= 2:
            # de hele module is een studiebronnenlijst: één document met de lijst én de pagina's erin
            tekst = f"## Module: {mnaam}\n\n{lijst}" + "".join(f"\n\n## {t}\n\n{x}" for t, x in ingesloten)
            uit[f"module:{module.get('id')}"] = {"titel": mnaam, "context": mnaam, "tekst": tekst}
        else:
            for t, x in ingesloten:
                uit[f"pagina:{t}"] = {"titel": t, "context": mnaam, "tekst": f"## {t}\n\n{x}"}
    for p in cv._alle(f"/courses/{course_id}/pages", {"published": "true"}):
        url = p.get("url")
        if not url or url in geziene:
            continue
        ptitel, ptekst = pagina_tekst(url)
        if ptekst and _is_studiebron(ptitel, ptekst):
            uit.setdefault(f"pagina:{ptitel}", {"titel": ptitel, "context": ptitel, "tekst": f"## {ptitel}\n\n{ptekst}"})
    return list(uit.values())


def importeer_studiebronnen(cfg: Config, con: sqlite3.Connection, vak_naam: str, cv: "Canvas",
                            log: Callable[[str], None] = print, juridisch: bool = False) -> int:
    """Zet studiebronnenpagina's uit Canvas als tekstbron in de app (bijv. 'Canvas - Studiebronnen.md').
    Bij een latere wijziging in Canvas wordt dezelfde bron bijgewerkt, niet gedupliceerd."""
    import hashlib
    vak = db.vak_of_fout(con, vak_naam)
    nieuw = bijgewerkt = 0
    for sb in studiebronnen(cv, vak["canvas_course_id"], log):
        naam = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", f"Canvas - {sb['titel']}".strip())[:120] + ".md"
        week = bepaal_week(Path(re.sub(r"[\\/]", "_", sb["context"] or "")) / naam)
        overzicht = ecli_overzicht(sb["tekst"]) if juridisch else ""   # alleen met het pakket Rechten
        inhoud = (f"# {sb['titel']} (overgenomen uit Canvas)\n\n{sb['tekst']}\n"
                  + (f"\n## Overzicht uitspraken op deze pagina\n\n{overzicht}\n" if overzicht else ""))
        h = hashlib.sha256(inhoud.encode("utf-8")).hexdigest()
        bestaand = con.execute("SELECT * FROM bronnen WHERE vak_id = ? AND titel = ?", (vak["id"], naam)).fetchone()
        if bestaand and bestaand["hash"] == h:
            continue
        doel = Path(bestaand["pad"]) if bestaand else \
            onder(cfg.bestanden, vak["naam"], f"Week {week}" if week else "Week onbekend", naam)
        doel.parent.mkdir(parents=True, exist_ok=True)
        doel.write_text(inhoud, encoding="utf-8")
        if bestaand:
            con.execute("UPDATE bronnen SET hash = ?, status = 'wacht' WHERE id = ?", (h, bestaand["id"]))
            bijgewerkt += 1
            log(f"Bijgewerkt uit Canvas: {naam} ({bestaand['code']})")
        else:
            code = db.nieuwe_code(con, vak["id"], week or 0, "slides")
            con.execute("INSERT INTO bronnen (vak_id, week, soort, code, titel, pad, hash, toegevoegd) VALUES (?,?,?,?,?,?,?,?)",
                        (vak["id"], week or 0, "slides", code, naam, str(doel), h, db.nu()))
            nieuw += 1
            log(f"Nieuw uit Canvas: {vak['naam']} / {naam} -> {code}")
        con.commit()
    if nieuw or bijgewerkt:
        log(f"{vak['naam']}: {nieuw} studiebronnenpagina('s) uit Canvas toegevoegd, {bijgewerkt} bijgewerkt.")
    return nieuw + bijgewerkt


def synchroniseer(cfg: Config, con: sqlite3.Connection, vak_naam: str, cv: Canvas,
                  log: Callable[[str], None] = print) -> int:
    vak = db.vak_of_fout(con, vak_naam)
    if not vak["canvas_course_id"]:
        raise RuntimeError(f"{vak['naam']} is nog niet aan een Canvas-vak gekoppeld.")
    nieuw = 0
    for context, f in cv.bestanden(vak["canvas_course_id"], log):
        naam = f.get("display_name") or f.get("filename") or f"bestand_{f['id']}"
        naam = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", naam).strip().rstrip(". ") or f"bestand_{f['id']}"   # één veilige bestandsnaam
        ext = Path(naam).suffix.lower()
        is_toets = ext in TOETS_EXT and bool(TOETS_RE.search(context) or TOETS_RE.search(Path(naam).stem))
        if not is_toets and ext not in AUDIO_EXT | SLIDE_EXT:
            continue
        if con.execute("SELECT 1 FROM canvas_bestanden WHERE canvas_id = ?", (f["id"],)).fetchone():
            continue
        if f.get("locked_for_user") or not f.get("url"):
            log(f"Overgeslagen (nog niet beschikbaar): {naam}")
            continue
        week = bepaal_week(Path(context.replace("/", "_")) / naam)
        submap = TOETS_MAP if is_toets else (f"Week {week}" if week else "Week onbekend")
        if not is_toets and ext != ".pptx" and ext not in AUDIO_EXT and not COLLEGEMATERIAAL_RE.search(naam):
            naam = f"Literatuur - {naam}"   # artikel of hoofdstuk: niet aan opnames koppelen
        doel = onder(cfg.inbox, vak["naam"], submap, naam)
        doel.parent.mkdir(parents=True, exist_ok=True)
        log(f"Downloaden: {context} / {naam}")
        cv.download(f, doel)
        con.execute("INSERT INTO canvas_bestanden (canvas_id, vak_id, naam, gedownload) VALUES (?,?,?,?)",
                    (f["id"], vak["id"], naam, db.nu()))
        con.commit()
        nieuw += 1
    log(f"{vak['naam']}: {nieuw} nieuwe bestand(en) van Canvas.")
    return nieuw


def koppel(con: sqlite3.Connection, vak_naam: str, course_id: int | None) -> str:
    vak = db.vind_vak(con, vak_naam) or db.maak_vak(con, vak_naam, STANDAARD_JARGON)
    con.execute("UPDATE vakken SET canvas_course_id = ? WHERE id = ?", (course_id, vak["id"]))
    con.commit()
    return f"{vak['naam']} gekoppeld aan Canvas-vak {course_id}." if course_id else f"{vak['naam']} ontkoppeld."

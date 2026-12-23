"""Panopto: opnames per vak automatisch ophalen.

Werkwijze:
- Inloggen gebeurt in hetzelfde Edge-venster als Canvas (eigen profiel); jij logt zelf in met je ERNA-account.
  Studiehulp bewaart daarna de cookies, net als bij Canvas.
- Per vak plak je één keer het adres van de Panopto-map (bijv.
  https://eur.cloud.panopto.eu/Panopto/Pages/Sessions/List.aspx#folderID="...").
- Ophalen: de lijst opnames (ook in submappen) wordt opgevraagd bij Panopto. Nieuwe opnames worden met
  yt-dlp gedownload naar inbox/<Vak>/Week N/ en daarna gewoon verwerkt.
- Week: uit de titel of mapnaam ('Week 3', 'wk3'), anders uit de opnamedatum en de startdatum van week 1
  die je per vak instelt, anders 'week onbekend'.
"""

from __future__ import annotations

import json
import re
import sqlite3
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Iterator
from urllib.parse import parse_qs, unquote, urlparse

import requests

from . import db
from .veilig import onder
from .canvas import NietIngelogd
from .canvas_browser import _SLOT, _bewaar_cookies, _cookiebestand, _profiel, _start_browser, laad_cookies, wacht
from .config import Config
from .pipeline import bepaal_week

STANDAARD_PANOPTO = "https://eur.cloud.panopto.eu"
Log = Callable[[str], None]


# ------------------------------------------------------------------ adressen

def basis_url(url: str | None = None) -> str:
    """'https://eur.cloud.panopto.eu/Panopto/Pages/...' -> 'https://eur.cloud.panopto.eu/Panopto'."""
    url = (url or STANDAARD_PANOPTO).strip()
    if not url.startswith("http"):
        url = "https://" + url
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}/Panopto"


def map_id(url: str) -> str | None:
    """Haalt folderID uit een Panopto-mapadres (staat meestal achter het #)."""
    for deel in (urlparse(url).fragment, urlparse(url).query):
        q = parse_qs(unquote(deel))
        if "folderID" in q:
            return q["folderID"][0].strip('"')
    m = re.search(r"folderID=(?:%22|\")?([0-9a-f-]{36})", url, re.IGNORECASE)
    return m.group(1) if m else None


# ------------------------------------------------------------------ sessie met cookies

def _cookies(cfg: Config) -> list[dict]:
    pad = _cookiebestand(cfg)
    if not pad.exists():
        return []
    try:
        return json.loads(pad.read_text(encoding="utf-8"))
    except ValueError:
        return []


def _panopto_cookies(cfg: Config, basis: str) -> list[dict]:
    host = urlparse(basis).netloc
    return [c for c in _cookies(cfg) if host.endswith(c.get("domain", "").lstrip("."))]


def _is_auth_cookie(c: dict, host: str) -> bool:
    """Panopto (ASP.NET) zet na inloggen een auth-cookie, meestal '.ASPXAUTH'."""
    if not host.endswith(c.get("domain", "").lstrip(".")) or "AUTH" not in c.get("name", "").upper():
        return False
    verloopt = c.get("expires", -1)
    return verloopt in (-1, None, 0) or verloopt > time.time()


def heeft_auth_cookie(cookies: list[dict], basis: str) -> bool:
    host = urlparse(basis).netloc
    return any(_is_auth_cookie(c, host) for c in cookies)


def _sessie(cfg: Config, basis: str) -> requests.Session:
    s = requests.Session()
    s.headers.update({"Accept": "application/json", "User-Agent": "Mozilla/5.0 Studiehulp"})
    for c in _panopto_cookies(cfg, basis):
        s.cookies.set(c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/"))
    return s


def _api(s: requests.Session, basis: str, pad: str, data: dict) -> dict:
    r = s.post(basis + pad, json=data, timeout=30, allow_redirects=False)
    if r.status_code in (301, 302, 401, 403):
        raise NietIngelogd("Niet (meer) ingelogd bij Panopto. Klik op 'Inloggen bij Panopto'.")
    r.raise_for_status()
    try:
        antwoord = r.json()
    except ValueError:
        raise NietIngelogd("Panopto gaf geen geldig antwoord; log opnieuw in.")
    if isinstance(antwoord, dict) and antwoord.get("ErrorCode") == 2:
        raise NietIngelogd("Niet (meer) ingelogd bij Panopto. Klik op 'Inloggen bij Panopto'.")
    return antwoord.get("d", antwoord) if isinstance(antwoord, dict) else antwoord


def _datum(waarde) -> datetime | None:
    """Panopto geeft '/Date(1733400000000)/' of '/Date(1733400000000+0100)/'."""
    if not waarde:
        return None
    m = re.search(r"(-?\d{10,})", str(waarde))
    if not m:
        return None
    return datetime.fromtimestamp(int(m.group(1)) / 1000, tz=timezone.utc).astimezone()


def sessies(cfg: Config, basis: str, folder_id: str, mapnaam: str = "", diepte: int = 0,
            s: requests.Session | None = None) -> Iterator[dict]:
    """Alle opnames in een map (en submappen tot 3 niveaus diep)."""
    s = s or _sessie(cfg, basis)
    pagina = 0
    while True:
        d = _api(s, basis, "/Services/Data.svc/GetSessions", {"queryParameters": {
            "folderID": folder_id, "page": pagina, "maxResults": 100, "sortColumn": 1,
            "getFolderData": True, "includePlaylists": False}})
        resultaten = (d or {}).get("Results") or []
        for r in resultaten:
            if r.get("DeliveryID"):
                yield {"id": r["DeliveryID"], "titel": (r.get("SessionName") or "Opname").strip(),
                       "start": _datum(r.get("StartTime")),
                       "map": mapnaam if diepte > 0 else (r.get("FolderName") or mapnaam),
                       "duur": r.get("Duration")}
        if pagina == 0 and diepte < 3:
            for sub in (d or {}).get("Subfolders") or []:
                if sub.get("ID"):
                    yield from sessies(cfg, basis, sub["ID"], sub.get("Name", ""), diepte + 1, s)
        if len(resultaten) < 100:
            break
        pagina += 1


_VAKCODE = re.compile(r"\b(R[A-Z]\d{3})\b")


def zoek_op_vakcode(cfg: Config, con: sqlite3.Connection, vak, basis: str, bekend: set[str],
                    log: Log = print) -> list[dict]:
    """Opnames die niet in de ingestelde map staan maar wel de vakcode in de titel hebben (bijv. 'RD113' en
    'RR113'): docenten zetten een college soms in een andere map. Alleen opnames van dit studiejaar."""
    titels = [r[0] for r in con.execute("SELECT titel FROM bronnen WHERE vak_id = ? AND soort = 'audio'", (vak["id"],))]
    titels += [r[0] for r in con.execute("SELECT titel FROM panopto_sessies WHERE vak_id = ?", (vak["id"],))]
    codes = sorted({c.upper() for t in titels for c in _VAKCODE.findall(t or "")})
    if not codes:
        return []
    vanaf = None
    if vak["week1_start"]:
        try:
            vanaf = datetime.fromisoformat(vak["week1_start"]).astimezone() - timedelta(days=14)
        except ValueError:
            pass
    s = _sessie(cfg, basis)
    extra: list[dict] = []
    for code in codes:
        res: list[dict] = []
        try:
            for pagina in range(10):
                d = _api(s, basis, "/Services/Data.svc/GetSessions", {"queryParameters": {
                    "query": code, "page": pagina, "maxResults": 100, "sortColumn": 1, "sortAscending": False,
                    "getFolderData": False, "includePlaylists": False}})
                deel = (d or {}).get("Results") or []
                res += deel
                if len(deel) < 100:
                    break
        except NietIngelogd:
            raise
        except Exception as e:
            log(f"Panopto: zoeken op {code} lukte niet ({str(e).splitlines()[0][:120]}).")
            continue
        met_code = [r for r in res if code in str(r.get("SessionName") or "").upper()]
        log(f"Panopto: zoeken op {code} gaf {len(res)} resultaten, {len(met_code)} met {code} in de titel. Nieuwste: "
            + "; ".join(f"{(r.get('SessionName') or '?')[:60]} ({(_datum(r.get('StartTime')) or datetime.min).strftime('%d-%m-%Y')}, map {str(r.get('FolderName') or '?')[:40]})"
                        for r in sorted(met_code or res, key=lambda r: _datum(r.get('StartTime')) or datetime.min.replace(tzinfo=timezone.utc), reverse=True)[:4]))
        for r in res:
            vid = str(r.get("DeliveryID") or "").lower()
            titel = (r.get("SessionName") or "").strip()
            start = _datum(r.get("StartTime"))
            if not vid or vid in bekend or code not in titel.upper():
                continue
            if vanaf and start and start < vanaf:
                continue   # oud studiejaar
            bekend.add(vid)
            extra.append({"id": r["DeliveryID"], "titel": titel or "Opname", "start": start,
                          "map": r.get("FolderName") or "", "duur": r.get("Duration")})
    if extra:
        log(f"{vak['naam']}: {len(extra)} opname(s) buiten de ingestelde map gevonden via de vakcode "
            f"({', '.join(codes)}).")
    return extra


def bereken_week(titel: str, mapnaam: str, start: datetime | None, week1: str | None) -> int:
    w = bepaal_week(Path(re.sub(r'[\\/:*?"<>|]', "_", mapnaam or "map")) / f"{titel}.mp4")
    if w:
        return w
    if start and week1:
        try:
            begin = date.fromisoformat(week1)
        except ValueError:
            return 0
        begin -= timedelta(days=begin.weekday())  # altijd vanaf de maandag van die week tellen
        dagen = (start.date() - begin).days
        return dagen // 7 + 1 if dagen >= 0 else 0
    return 0


# ------------------------------------------------------------------ download

def _cookies_txt(cfg: Config, basis: str) -> Path:
    """Netscape-cookiebestand voor yt-dlp."""
    pad = _profiel(cfg) / "panopto-cookies.txt"
    regels = ["# Netscape HTTP Cookie File"]
    for c in _panopto_cookies(cfg, basis):
        domein = c.get("domain", "")
        verloopt = int(c["expires"]) if c.get("expires", -1) not in (-1, None) else 0
        regels.append("\t".join([domein, "TRUE" if domein.startswith(".") else "FALSE", c.get("path", "/"),
                                 "TRUE" if c.get("secure") else "FALSE", str(verloopt), c["name"], c["value"]]))
    pad.write_text("\n".join(regels) + "\n", encoding="utf-8")
    return pad


def _ffmpeg() -> str | None:
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _veilige_naam(t: str) -> str:
    t = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", t)
    return re.sub(r"\s+", " ", t).strip()[:120] or "Opname"


# De app hangt hier een functie aan om de voortgang van een download live te tonen.
VOORTGANG: Callable[[dict | None], None] | None = None


def _meld_voortgang(d: dict) -> None:
    if VOORTGANG is None:
        return
    try:
        if d.get("status") == "downloading":
            totaal = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            VOORTGANG({"bestand": Path(d.get("filename") or "").name, "bytes": d.get("downloaded_bytes") or 0,
                       "totaal": totaal, "snelheid": d.get("speed") or 0, "eta": d.get("eta")})
        elif d.get("status") in ("finished", "error"):
            VOORTGANG(None)
    except Exception:
        pass


def download(cfg: Config, basis: str, sessie: dict, doelmap: Path, log: Log = print) -> tuple[Path, int | None]:
    """Downloadt één opname (bij voorkeur alleen audio). Geeft (pad, timestamp van de opname)."""
    import yt_dlp

    url = f"{basis}/Pages/Viewer.aspx?id={sessie['id']}"
    doelmap.mkdir(parents=True, exist_ok=True)
    gedownload: list[str] = []
    opties = {
        "cookiefile": str(_cookies_txt(cfg, basis)),
        # Alleen audio als die los beschikbaar is; anders de kleinste versie mét geluid.
        "format": "bestaudio/worst[acodec!=none][height>=360]/worst[acodec!=none]/best",
        # Zonder bekende titel neemt yt-dlp de titel uit Panopto zelf.
        "outtmpl": str(doelmap / (sessie.get("voorvoegsel", "")
                                  + (_veilige_naam(sessie["titel"]).replace("%", "%%") if sessie.get("titel") else "%(title).100B")
                                  + f" [{sessie['id'][:8]}].%(ext)s")),
        "quiet": True, "no_warnings": True, "noprogress": True,
        "windowsfilenames": True,
        "progress_hooks": [lambda d: d.get("status") == "finished" and gedownload.append(d["filename"]), _meld_voortgang],
    }
    if ff := _ffmpeg():
        opties["ffmpeg_location"] = ff
    with yt_dlp.YoutubeDL(opties) as ydl:
        try:
            info = ydl.extract_info(url, download=True)
        except yt_dlp.utils.DownloadError as e:
            if "login" in str(e).lower() or "cookies" in str(e).lower():
                raise NietIngelogd("Niet (meer) ingelogd bij Panopto. Klik op 'Inloggen bij Panopto'.") from e
            raise
        pad = Path(ydl.prepare_filename(info))
    for kandidaat in [pad, *map(Path, gedownload)]:
        if kandidaat.exists():
            pad = kandidaat
            break
    else:  # na samenvoegen kan de extensie anders zijn
        gelijk = sorted((p for p in doelmap.iterdir() if f"[{sessie['id'][:8]}]." in p.name and not p.name.endswith(".part")),
                        key=lambda p: p.stat().st_mtime)
        if gelijk:
            pad = gelijk[-1]
    return pad, info.get("timestamp")


# ------------------------------------------------------------------ ophalen per vak

_MAANDEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober",
            "november", "december"]
_DATUM_RE = re.compile(r"\b(\d{1,2})[ -](" + "|".join(_MAANDEN) + r")[ -](20\d\d)\b", re.I)


def _datum_in(tekst: str) -> str | None:
    m = _DATUM_RE.search(tekst or "")
    return f"{int(m[1])}-{_MAANDEN.index(m[2].lower()) + 1}-{m[3]}" if m else None


def _plat(t: str) -> str:
    t = re.sub(r"\.(mp4|m4a|mp3|wav|mkv|webm)$", "", (t or "").lower())
    t = re.sub(r"\[[0-9a-f]{8}\]", "", t)
    return re.sub(r"[^a-z0-9]", "", t)


def al_aanwezig(con: sqlite3.Connection, vak_id: int, sessie: dict) -> bool:
    """Staat deze Panopto-opname al als audio in de app (zelf toegevoegd)? Op titel of op de datum in de titel."""
    titels = [r[0] for r in con.execute("SELECT titel FROM bronnen WHERE vak_id = ? AND soort = 'audio'", (vak_id,))]
    sp = _plat(sessie.get("titel", ""))
    if sp and any(_plat(t) == sp or (len(sp) > 12 and sp in _plat(t)) for t in titels):
        return True
    d = _datum_in(sessie.get("titel", ""))
    soort = (sessie.get("titel", "").split() or [""])[0].lower()   # hoorcollege / gastcollege / ...
    return bool(d) and any(_datum_in(t) == d and (t.lower().startswith(soort) or not soort) for t in titels)


def synchroniseer(cfg: Config, con: sqlite3.Connection, vak_naam: str, log: Log = print) -> int:
    vak = db.vak_of_fout(con, vak_naam)
    if not vak["panopto_url"]:
        raise RuntimeError(f"Voor {vak['naam']} is nog geen Panopto-map ingesteld.")
    basis, fid = basis_url(vak["panopto_url"]), map_id(vak["panopto_url"])
    if not fid:
        raise RuntimeError(f"Kan geen map-ID vinden in het Panopto-adres van {vak['naam']}. Kopieer het adres van de map opnieuw.")
    lijst = list(sessies(cfg, basis, fid))
    if not lijst and con.execute("SELECT 1 FROM panopto_sessies WHERE vak_id = ? AND gedownload NOT LIKE 'niet%' LIMIT 1",
                                 (vak["id"],)).fetchone():
        raise NietIngelogd("Panopto geeft de map van dit vak leeg terug terwijl er eerder opnames in stonden: je "
                           "Panopto-sessie is verlopen. Log opnieuw in bij Panopto (Instellingen › Koppelingen).")
    lijst += zoek_op_vakcode(cfg, con, vak, basis, {x["id"].lower() for x in lijst}, log)
    if not lijst:
        try:
            d = _api(_sessie(cfg, basis), basis, "/Services/Data.svc/GetSessions", {"queryParameters": {
                "folderID": fid, "page": 0, "maxResults": 5, "sortColumn": 1, "getFolderData": True, "includePlaylists": False}})
            log(f"Panopto (controle map {fid[:8]}): sleutels {sorted((d or {}).keys())[:12]}, "
                f"TotalNumber={(d or {}).get('TotalNumber')}, submappen={len((d or {}).get('Subfolders') or [])}, "
                f"map={str((d or {}).get('FolderName') or ((d or {}).get('Folder') or {}).get('Name') or '?')[:60]}")
        except Exception as e:
            log(f"Panopto (controle map): {str(e).splitlines()[0][:200]}")
        ingelogd = heeft_auth_cookie(_cookies(cfg), basis)
        log(f"{vak['naam']}: Panopto gaf 0 opnames terug voor deze map. "
            + ("Controleer of het mapadres klopt." if ingelogd else
               "Je bent waarschijnlijk niet ingelogd bij Panopto: klik op 'Inloggen bij Panopto' en log in het venster echt in."))
        return 0
    nieuw = 0
    for sessie in lijst:
        r = con.execute("SELECT gedownload FROM panopto_sessies WHERE lower(sessie_id) = lower(?)", (sessie["id"],)).fetchone()
        if r:
            # 'Overgeslagen' betekende: die heb ik al. Staat hij toch niet in de app, dan alsnog ophalen.
            if str(r[0]).startswith("overgeslagen") and not al_aanwezig(con, vak["id"], sessie):
                con.execute("DELETE FROM panopto_sessies WHERE lower(sessie_id) = lower(?)", (sessie["id"],))
                con.commit()
                log(f"Panopto: '{sessie['titel']}' was overgeslagen maar staat niet in de app; wordt alsnog opgehaald.")
            else:
                continue
        week = bereken_week(sessie["titel"], sessie["map"], sessie["start"], vak["week1_start"])
        tijdelijk = cfg.basis / ".panopto-download"
        log(f"Panopto downloaden: {sessie['titel']}")
        try:
            pad, ts = download(cfg, basis, sessie, tijdelijk, log)
        except NietIngelogd:
            raise
        except Exception as e:
            fout = str(e).splitlines()[0][:200]
            log(f"  Mislukt: {sessie['titel']}: {fout}")
            con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES (?, ?)",
                        (f"panopto_mislukt:{sessie['id'].lower()}", f"{db.nu()} | {vak['naam']} | {sessie['titel']} | {fout}"))
            con.commit()
            continue
        con.execute("DELETE FROM meta WHERE sleutel = ?", (f"panopto_mislukt:{sessie['id'].lower()}",))
        if not week and ts:
            week = bereken_week(sessie["titel"], "", datetime.fromtimestamp(ts).astimezone(), vak["week1_start"])
        doel = onder(cfg.inbox, vak["naam"], f"Week {week}" if week else "Week onbekend", pad.name)
        doel.parent.mkdir(parents=True, exist_ok=True)
        pad.replace(doel)
        con.execute("INSERT INTO panopto_sessies (sessie_id, vak_id, titel, gedownload) VALUES (?,?,?,?)",
                    (sessie["id"], vak["id"], sessie["titel"], db.nu()))
        con.commit()
        log(f"  -> {vak['naam']} / {'week ' + str(week) if week else 'week onbekend'}")
        nieuw += 1
    log(f"{vak['naam']}: {len(lijst)} opname(s) in Panopto, {nieuw} nieuw gedownload.")
    return nieuw


# ------------------------------------------------------------------ kennisclips uit Canvas

_GUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_PANOPTO_URL_RE = re.compile(r"https?://[^\s\"'<>]*panopto[^\s\"'<>]*", re.I)
_VIDEO_ID_RE = re.compile(r"[?&#](?:id|deliveryid|sessionid|custom_context_delivery|custom_context_session)=\"?(" + _GUID + ")", re.I)


_HOST_RE = re.compile(r"https?://([\w.-]*panopto\.(?:com|eu))(?=[/?#:]|$)", re.I)


def _panopto_basis_in(url: str) -> str:
    """Basis van de Panopto-server in een adres. Een Canvas-adres als
    'https://canvas.eur.nl/courses/1/external_tools/retrieve?url=https://eur.cloud.panopto.eu/...' bevat de echte
    server pas verderop; dan die nemen (anders probeert de app de video bij Canvas op te halen: HTTP 404)."""
    hosts = _HOST_RE.findall(url or "")
    return f"https://{hosts[-1]}/Panopto" if hosts else basis_url(STANDAARD_PANOPTO)


def panopto_ids_in(tekst: str) -> list[tuple[str, str]]:
    """Alle Panopto-video's in HTML of een adres: [(basis-url, delivery-id)].
    Herkent Viewer.aspx?id=, Embed.aspx?id=, LTI-koppelingen (custom_context_delivery=) en de varianten
    die Canvas inpakt in /external_tools/retrieve?url=... (versleuteld met %xx en &amp;).
    Koppelingen naar een map (folderID) zijn geen video en worden overgeslagen."""
    import html as htmlmod
    t = htmlmod.unescape(tekst or "")
    for _ in range(3):          # Canvas pakt adressen soms dubbel in
        t2 = unquote(t)
        if t2 == t:
            break
        t = htmlmod.unescape(t2)
    uit: list[tuple[str, str]] = []
    gezien: set[str] = set()
    for url in _PANOPTO_URL_RE.findall(t):
        for m in _VIDEO_ID_RE.finditer(url):
            vid = m.group(1).lower()
            if vid not in gezien:
                gezien.add(vid)
                uit.append((_panopto_basis_in(url), vid))
    return uit


def sessie_info(cfg: Config, basis: str, delivery_id: str) -> dict:
    """Titel (en mapnaam) van één opname; leeg als Panopto dat niet geeft."""
    try:
        s = _sessie(cfg, basis)
        r = s.post(f"{basis}/Pages/Viewer/DeliveryInfo.aspx", timeout=30, allow_redirects=False,
                   data={"deliveryId": delivery_id, "responseType": "json", "isLiveNotes": "false",
                         "refreshAuthCookie": "true", "isActiveBroadcast": "false", "isEditing": "false",
                         "isKollectiveAgentInstalled": "false", "isEmbed": "false"})
        d = r.json() if r.ok else {}
        if d.get("ErrorCode") == 2 or r.status_code in (301, 302, 401, 403):
            raise NietIngelogd("Niet (meer) ingelogd bij Panopto. Klik op 'Inloggen bij Panopto'.")
        lev = d.get("Delivery") or {}
        return {"titel": (lev.get("SessionName") or "").strip(), "map": (lev.get("SessionGroupLongName") or "").strip()}
    except NietIngelogd:
        raise
    except Exception:
        return {}


_CLIP_WOORDEN = re.compile(r"kennisclip|webcast|weblecture|clip\b|video", re.I)


_STOP = {"kennisclip", "webcast", "clip", "video", "het", "een", "van", "de", "en", "deel"}


def _woorden(t: str) -> set[str]:
    return {w for w in re.findall(r"[a-zà-ÿ]{3,}", (t or "").lower())} - _STOP


def zoek_op_titel(cfg: Config, basis: str, titel: str, log: Log = print) -> dict | None:
    """Zoekt in Panopto een opname met (vrijwel) dezelfde titel. Voor kennisclips waarvan de link op Canvas
    naar een verwijderde of afgeschermde kopie wijst, terwijl dezelfde clip elders in Panopto wel staat."""
    gezocht = _woorden(titel)
    if len(gezocht) < 2:
        return None
    try:
        d = _api(_sessie(cfg, basis), basis, "/Services/Data.svc/GetSessions", {"queryParameters": {
            "query": " ".join(sorted(gezocht)), "page": 0, "maxResults": 50, "sortColumn": 1, "sortAscending": False,
            "getFolderData": False, "includePlaylists": False}})
    except NietIngelogd:
        raise
    except Exception:
        return None
    beste, score = None, 0.0
    nummer = re.search(r"\b(\d{1,2})\b", titel or "")
    for r in (d or {}).get("Results") or []:
        naam = (r.get("SessionName") or "").strip()
        if not r.get("DeliveryID") or not naam:
            continue
        s_ = len(gezocht & _woorden(naam)) / len(gezocht)
        if nummer and re.search(rf"\b{nummer.group(1)}\b", naam):
            s_ += 0.1
        if s_ > score:
            beste, score = r, s_
    if beste is None or score < 0.75:
        return None
    return {"id": str(beste["DeliveryID"]).lower(), "titel": (beste.get("SessionName") or "").strip()}


def kennisclips(cfg: Config, con: sqlite3.Connection, vak_naam: str, verwijzingen: list[dict],
                log: Log = print) -> int:
    """Downloadt de Panopto-video's die in Canvas zijn gevonden en nog niet in de app staan."""
    vak = db.vak_of_fout(con, vak_naam)
    if not verwijzingen:
        return 0
    nieuw = al = mislukt = 0
    aantal = len(verwijzingen)
    verwijzingen = list(verwijzingen)
    for v in verwijzingen:
        r = con.execute("SELECT gedownload FROM panopto_sessies WHERE lower(sessie_id) = ?", (v["id"],)).fetchone()
        if r and not str(r[0]).startswith("niet beschikbaar"):
            al += 1
            continue
        if r:   # eerder dode link: alleen nog proberen via zoeken op titel
            vervanger = zoek_op_titel(cfg, v["basis"], v.get("hint") or str(r[0]), log)
            if not vervanger or con.execute("SELECT 1 FROM panopto_sessies WHERE lower(sessie_id) = ?", (vervanger["id"],)).fetchone():
                al += 1
                continue
            log(f"Kennisclip '{v.get('hint')}' gevonden onder een ander adres in Panopto: {vervanger['titel']}")
            v = {**v, "id": vervanger["id"]}
        info = sessie_info(cfg, v["basis"], v["id"])
        titel = info.get("titel") or ""
        # Een college (ook via een losse link) krijgt geen 'Kennisclip - ' ervoor: dan koppelt de app er de slides aan.
        voorvoegsel = "" if (_CLIP_WOORDEN.search(titel) or re.search(r"college", titel, re.I)) else "Kennisclip - "
        # Onbekende titel: yt-dlp vult hem in bij het downloaden (niet de Canvas-paginatitel, want daar
        # staan vaak meerdere clips op).
        sessie = {"id": v["id"], "titel": titel or None, "voorvoegsel": voorvoegsel}
        titel = voorvoegsel + (titel or v.get("hint") or "Kennisclip")
        if sessie["titel"] and al_aanwezig(con, vak["id"], {"id": v["id"], "titel": titel}):
            con.execute("INSERT OR IGNORE INTO panopto_sessies (sessie_id, vak_id, titel, gedownload) VALUES (?,?,?,?)",
                        (v["id"], vak["id"], titel, "overgeslagen (al aanwezig)"))
            con.commit()
            al += 1
            continue
        week = (bepaal_week(Path(re.sub(r"[\\/]", "_", v.get("context") or "")) / "x")
                or bepaal_week(Path(re.sub(r"[\\/]", "_", v.get("hint") or "x")))
                or bereken_week(titel, info.get("map", ""), None, None))
        log(f"Kennisclip downloaden: {titel}")
        try:
            pad, ts = download(cfg, v["basis"], sessie, cfg.basis / ".panopto-download", log)
        except NietIngelogd:
            raise
        except Exception as e:
            fout = str(e).splitlines()[0][:200]
            if ("isn't available" in fout or "may have been deleted" in fout) and not v.get("_vervangen"):
                vervanger = zoek_op_titel(cfg, v["basis"], v.get("hint") or titel, log)
                if vervanger and not con.execute("SELECT 1 FROM panopto_sessies WHERE lower(sessie_id) = ?", (vervanger["id"],)).fetchone():
                    log(f"  De link op Canvas is dood, maar dezelfde clip staat elders in Panopto: {vervanger['titel']}. Die wordt opgehaald.")
                    con.execute("INSERT OR REPLACE INTO panopto_sessies (sessie_id, vak_id, titel, gedownload) VALUES (?,?,?,?)",
                                (v["id"], vak["id"], titel, "vervangen door " + vervanger["id"]))
                    con.execute("DELETE FROM meta WHERE sleutel = ?", (f"panopto_mislukt:{v['id']}",))
                    con.commit()
                    verwijzingen.append({**v, "id": vervanger["id"], "_vervangen": True})
                    continue
            if ("isn't available" in fout or "may have been deleted" in fout) and vak["panopto_url"] and map_id(vak["panopto_url"]) \
                    and map_leeg_voor_gast(cfg, basis_url(vak["panopto_url"]), map_id(vak["panopto_url"])):
                raise NietIngelogd("Panopto behandelt je als gast: je sessie is verlopen. Log opnieuw in bij Panopto "
                                   "(Instellingen › Koppelingen).")
            if "isn't available" in fout or "may have been deleted" in fout:
                # Video bestaat niet meer bij Panopto (dode link op Canvas): niet elke keer opnieuw proberen.
                log(f"  Niet meer beschikbaar bij Panopto (verwijderd of afgeschermd): {titel}. De link op Canvas is dood.")
                con.execute("INSERT OR REPLACE INTO panopto_sessies (sessie_id, vak_id, titel, gedownload) VALUES (?,?,?,?)",
                            (v["id"], vak["id"], titel, "niet beschikbaar " + db.nu()))
                con.execute("DELETE FROM meta WHERE sleutel = ?", (f"panopto_mislukt:{v['id']}",))
                con.commit()
                continue
            log(f"  Mislukt: {titel} ({v['id'][:8]}): {fout}")
            con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES (?, ?)",
                        (f"panopto_mislukt:{v['id']}", f"{db.nu()} | {vak['naam']} | {titel} | {fout}"))
            con.commit()
            mislukt += 1
            continue
        con.execute("DELETE FROM meta WHERE sleutel = ?", (f"panopto_mislukt:{v['id']}",))
        if not week and ts:
            week = bereken_week(titel, "", datetime.fromtimestamp(ts).astimezone(), vak["week1_start"])
        if not sessie["titel"]:
            titel = re.sub(r"\s*\[[0-9a-f]{8}\]$", "", pad.stem) or titel
        doel = onder(cfg.inbox, vak["naam"], f"Week {week}" if week else "Week onbekend", pad.name)
        doel.parent.mkdir(parents=True, exist_ok=True)
        pad.replace(doel)
        con.execute("INSERT OR REPLACE INTO panopto_sessies (sessie_id, vak_id, titel, gedownload) VALUES (?,?,?,?)",
                    (v["id"], vak["id"], titel, db.nu()))
        con.commit()
        log(f"  -> {vak['naam']} / {'week ' + str(week) if week else 'week onbekend'}")
        nieuw += 1
    log(f"{vak['naam']}: {aantal} Panopto-video('s) in Canvas gevonden, {nieuw} nieuw gedownload, "
        f"{al} stonden er al in" + (f", {mislukt} mislukt (worden de volgende keer opnieuw geprobeerd)." if mislukt else "."))
    return nieuw


def markeer_bestaande(cfg: Config, con: sqlite3.Connection, vak_naam: str) -> str:
    """Markeert alle opnames die nu in de map staan als 'al opgehaald', zonder te downloaden.
    Handig als je die colleges al zelf hebt toegevoegd."""
    vak = db.vak_of_fout(con, vak_naam)
    if not vak["panopto_url"]:
        raise ValueError(f"Stel eerst de Panopto-map van {vak['naam']} in.")
    basis, fid = basis_url(vak["panopto_url"]), map_id(vak["panopto_url"])
    n, niet = 0, 0
    for sessie in sessies(cfg, basis, fid):
        if not al_aanwezig(con, vak["id"], sessie):
            niet += 1          # nog niet in de app: niet overslaan, die wil je juist hebben
            continue
        cur = con.execute("INSERT OR IGNORE INTO panopto_sessies (sessie_id, vak_id, titel, gedownload) VALUES (?,?,?,?)",
                          (sessie["id"], vak["id"], sessie["titel"], "overgeslagen " + db.nu()))
        n += cur.rowcount
    con.commit()
    return (f"{n} opname(s) van {vak['naam']} die je al had, worden overgeslagen."
            + (f" {niet} opname(s) staan nog niet in de app en worden bij de volgende keer ophalen gedownload." if niet else ""))


def stel_in(con: sqlite3.Connection, vak_naam: str, panopto_url: str | None = None, week1_start: str | None = None) -> str:
    vak = db.vak_of_fout(con, vak_naam)
    if panopto_url is not None:
        url = panopto_url.strip()
        if url and not map_id(url):
            raise ValueError("Dit is geen Panopto-mapadres. Open in Panopto de map van het vak en kopieer het adres uit de adresbalk.")
        con.execute("UPDATE vakken SET panopto_url = ? WHERE id = ?", (url or None, vak["id"]))
    if week1_start is not None:
        if week1_start:
            date.fromisoformat(week1_start)  # controle
        con.execute("UPDATE vakken SET week1_start = ? WHERE id = ?", (week1_start or None, vak["id"]))
    con.commit()
    return f"Panopto-instellingen voor {vak['naam']} opgeslagen."


# ------------------------------------------------------------------ inloggen

_JS_PANOPTO = """async (basis) => {
  try {
    const r = await fetch(basis + '/Services/Data.svc/GetSessions', {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
      body: JSON.stringify({queryParameters: {page: 0, maxResults: 1}})});
    return [r.status, (await r.text()).slice(0, 300)];
  } catch (e) { return [0, String(e)]; }
}"""


_JS_MAP = """async ([basis, fid]) => {
  try {
    const r = await fetch(basis + '/Services/Data.svc/GetSessions', {method: 'POST', credentials: 'same-origin',
      headers: {'Content-Type': 'application/json', 'Accept': 'application/json'},
      body: JSON.stringify({queryParameters: {folderID: fid, page: 0, maxResults: 1}})});
    return [r.status, (await r.text()).slice(0, 2000)];
  } catch (e) { return [0, String(e)]; }
}"""


def _controleer(context, basis: str) -> tuple[bool, str]:
    """Vraagt vanuit een geopende Panopto-pagina of we zijn ingelogd (ErrorCode 2 = niet ingelogd)."""
    host = urlparse(basis).netloc
    notities = []
    for pg in list(context.pages):
        try:
            adres = pg.url
        except Exception:
            continue
        if urlparse(adres).netloc != host:
            notities.append(f"tabblad op {adres.split('?')[0][:70]}")
            continue
        if "/Auth/" in adres or "login" in adres.lower():
            notities.append("Panopto-inlogpagina")
            continue
        try:
            status, tekst = pg.evaluate(_JS_PANOPTO, basis)
        except Exception as e:
            notities.append(f"pagina nog niet klaar ({str(e).splitlines()[0][:50]})")
            continue
        if status == 200 and '"ErrorCode":2' not in tekst.replace(" ", ""):
            return True, "ingelogd"
        notities.append(f"Panopto antwoordde {status}")
    return False, "; ".join(notities) or "geen tabbladen open"


def _testmappen(cfg: Config) -> list[str]:
    """Map-ID's van de vakken, om te controleren of Panopto echt opnames teruggeeft."""
    try:
        con = db.verbind(cfg.db_pad)
        ids = [map_id(r[0]) for r in con.execute("SELECT panopto_url FROM vakken WHERE panopto_url IS NOT NULL")]
        con.close()
        return [i for i in ids if i]
    except Exception:
        return []


def _echt_ingelogd(cfg: Config, context, basis: str) -> tuple[bool, str]:
    """Strenge controle: geen inlogpagina, Panopto-API zonder fout, én een auth-cookie
    of zichtbare opnames in een van je eigen vakmappen."""
    gelukt, uitleg = _controleer(context, basis)
    if not gelukt:
        return False, uitleg
    mappen = _testmappen(cfg)[:3]
    # Een oud inlogcookie kan nog bestaan terwijl de sessie verlopen is; daarom eerst echt kijken of je
    # opnames in je eigen vakmappen ziet, en alleen zonder vakmappen op het cookie vertrouwen.
    if not mappen and heeft_auth_cookie(context.cookies(), basis):
        return True, "ingelogd (inlogcookie gevonden)"
    for fid in mappen:
        for pg in context.pages:
            try:
                if urlparse(pg.url).netloc != urlparse(basis).netloc:
                    continue
                status, tekst = pg.evaluate(_JS_MAP, [basis, fid])
                if status == 200 and '"DeliveryID"' in tekst:
                    return True, "ingelogd (opnames zichtbaar)"
            except Exception:
                pass
            break
    return False, "nog geen inlog gezien (Panopto toont alleen openbare inhoud)"


def inloggen(cfg: Config, basis: str, max_seconden: int = 600, log: Log = print) -> bool:
    from playwright.sync_api import sync_playwright

    with _SLOT, sync_playwright() as p:
        context = _start_browser(p, _profiel(cfg), zichtbaar=True)
        laad_cookies(cfg, context)
        try:
            pagina = context.pages[0] if context.pages else context.new_page()
            pagina.goto(basis + "/Pages/Auth/Login.aspx?ReturnUrl=%2FPanopto%2FPages%2FSessions%2FList.aspx",
                        wait_until="domcontentloaded")
            log("Log in het geopende venster in bij Panopto (met je ERNA-account). Het venster sluit vanzelf.")
            einde, ronde = time.time() + max_seconden, 0
            while time.time() < einde:
                if not context.pages:
                    log("Inlogvenster gesloten.")
                    return False
                gelukt, uitleg = _echt_ingelogd(cfg, context, basis)
                if not gelukt and time.time() > einde - max_seconden + 120 and heeft_auth_cookie(context.cookies(), basis):
                    gelukt, uitleg = True, "ingelogd (cookie), maar je vakmap blijft leeg: controleer het Panopto-mapadres van je vakken"
                if gelukt:
                    _bewaar_cookies(cfg, context)
                    try:
                        _api(_sessie(cfg, basis), basis, "/Services/Data.svc/GetSessions",
                             {"queryParameters": {"page": 0, "maxResults": 1}})
                        log(f"Ingelogd bij Panopto: {uitleg}.")
                    except Exception as e:
                        log(f"Ingelogd in het venster, maar Panopto weigert verzoeken van buiten de browser: {e}")
                    return True
                if ronde % 10 == 0:
                    log(f"Wacht op inloggen bij Panopto… ({uitleg})")
                ronde += 1
                wacht(context)
            log("Inloggen duurde te lang; probeer het opnieuw.")
            return False
        finally:
            try:
                context.close()
            except Exception:
                pass


def map_leeg_voor_gast(cfg: Config, basis: str, fid: str) -> bool:
    """True als Panopto een vakmap leeg teruggeeft. Panopto geeft bij een verlopen sessie geen fout, maar
    behandelt je als gast: dan zie je alleen openbare video's en zijn de vakmappen leeg."""
    d = _api(_sessie(cfg, basis), basis, "/Services/Data.svc/GetSessions", {"queryParameters": {
        "folderID": fid, "page": 0, "maxResults": 1, "sortColumn": 1, "getFolderData": True, "includePlaylists": False}})
    return not ((d or {}).get("TotalNumber") or (d or {}).get("Results") or (d or {}).get("Subfolders"))


def status(cfg: Config, basis: str, controle_map: str | None = None) -> dict:
    if not heeft_auth_cookie(_cookies(cfg), basis):
        return {"ingelogd": False, "reden": "nog niet ingelogd"}
    try:
        _api(_sessie(cfg, basis), basis, "/Services/Data.svc/GetSessions", {"queryParameters": {"page": 0, "maxResults": 1}})
        if controle_map and map_leeg_voor_gast(cfg, basis, controle_map):
            return {"ingelogd": False, "reden": "je Panopto-sessie is verlopen (de vakmap is leeg voor een gast)"}
        return {"ingelogd": True}
    except requests.ConnectionError:
        return {"ingelogd": False, "reden": "Panopto is niet bereikbaar."}
    except Exception as e:
        return {"ingelogd": False, "reden": str(e)}

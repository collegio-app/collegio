"""Inloggen bij Canvas via een echt browservenster (Microsoft Edge), zonder API-token.

- `inloggen()` opent een Edge-venster met een eigen profiel (los van je gewone Edge). Jij logt daar
  zelf in, inclusief eventuele tweestapsverificatie. Studiehulp ziet je wachtwoord nooit; het wacht
  alleen tot Canvas laat zien dat je ingelogd bent en bewaart dan de sessiecookies.
- `canvas_sessie()` geeft een Canvas-object dat die cookies gebruikt. Is de sessie verlopen, dan
  probeert hij eerst onzichtbaar te vernieuwen (werkt als je bij de universiteit 'ingelogd blijven'
  koos); lukt dat niet, dan moet je opnieuw op 'Inloggen bij Canvas' klikken.

De cookies staan in <datamap>/.canvas-profiel/, alleen op je eigen computer.
"""

from __future__ import annotations

import json
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

import requests

from .canvas import Canvas, NietIngelogd, haal_token
from .config import Config

_SLOT = threading.Lock()  # het browserprofiel kan maar door één venster tegelijk gebruikt worden


def _profiel(cfg: Config) -> Path:
    p = cfg.basis / ".canvas-profiel"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _cookiebestand(cfg: Config) -> Path:
    return _profiel(cfg) / "studiehulp-cookies.json"


def _start_browser(p, profiel: Path, zichtbaar: bool):
    fouten = []
    for kanaal in ("msedge", "chrome", None):  # Edge zit op elke Windows-pc
        # Eerst met sandbox (normale, veilige stand van Edge, geen waarschuwingsbalk);
        # alleen als dat niet start, zonder.
        for sandbox in (True, False):
            try:
                return p.chromium.launch_persistent_context(
                    str(profiel / "browser"), channel=kanaal, headless=not zichtbaar,
                    viewport=None if zichtbaar else {"width": 1200, "height": 900},
                    chromium_sandbox=sandbox,
                    ignore_default_args=["--enable-automation"] + (["--no-sandbox"] if sandbox else []),
                    args=["--start-maximized"] if zichtbaar else [])
            except Exception as e:
                fouten.append(f"{kanaal or 'chromium'}{'' if sandbox else ' (zonder sandbox)'}: {str(e).splitlines()[0]}")
                if "is not found" in str(e) or "not installed" in str(e).lower():
                    break  # deze browser bestaat niet; zonder sandbox proberen heeft geen zin
    raise RuntimeError("Kon geen browser starten. " + " | ".join(fouten))


_JS_CONTROLE = """async () => {
  try {
    const r = await fetch('/api/v1/users/self', {credentials: 'same-origin', headers: {'Accept': 'application/json'}});
    return [r.status, (await r.text()).slice(0, 300)];
  } catch (e) { return [0, String(e)]; }
}"""


def _controleer(context, url: str) -> tuple[bool, str]:
    """Is de gebruiker ingelogd? Eerst vanuit een geopende Canvas-pagina (precies zoals Canvas zelf het doet),
    anders via een los verzoek met dezelfde cookies. Geeft (gelukt, toelichting voor het logboek)."""
    notities = []
    for pg in list(context.pages):
        try:
            adres = pg.url
        except Exception:
            continue
        if not adres.startswith(url):
            notities.append(f"tabblad op {adres.split('?')[0][:70]}")
            continue
        try:
            status, tekst = pg.evaluate(_JS_CONTROLE)
            if status == 200 and '"id"' in tekst:
                return True, "ingelogd (gecontroleerd vanuit de Canvas-pagina)"
            notities.append(f"Canvas-pagina: API gaf {status}")
        except Exception as e:
            notities.append(f"Canvas-pagina nog niet klaar ({str(e).splitlines()[0][:60]})")
    try:
        r = context.request.get(f"{url}/api/v1/users/self", timeout=15000)
        if r.status == 200 and '"id"' in r.text():
            return True, "ingelogd"
        notities.append(f"los verzoek: {r.status}")
    except Exception as e:
        notities.append(f"los verzoek mislukt: {str(e).splitlines()[0][:60]}")
    return False, "; ".join(notities) or "geen tabbladen open"


def wacht(context, ms: int = 2000) -> None:
    """Wachten zónder de browser stil te leggen: Playwright verwerkt alleen tijdens eigen aanroepen
    wat er in het venster gebeurt (zoals een doorverwijzing). Met time.sleep blijft page.url dan oud."""
    for pg in list(context.pages):
        try:
            pg.wait_for_timeout(ms)
            return
        except Exception:
            continue
    time.sleep(ms / 1000)


def _ingelogd(context, url: str) -> bool:
    return _controleer(context, url)[0]


def _bewaar_cookies(cfg: Config, context) -> None:
    """Voegt de cookies van dit venster samen met eerder bewaarde (Canvas én Panopto blijven zo bewaard)."""
    pad = _cookiebestand(cfg)
    alle: dict[tuple, dict] = {}
    if pad.exists():
        try:
            for c in json.loads(pad.read_text(encoding="utf-8")):
                alle[(c["name"], c.get("domain"), c.get("path"))] = c
        except ValueError:
            pass
    for c in context.cookies():
        alle[(c["name"], c.get("domain"), c.get("path"))] = c
    pad.write_text(json.dumps(list(alle.values())), encoding="utf-8")


def laad_cookies(cfg: Config, context) -> None:
    """Zet bewaarde cookies (ook sessiecookies, die een browserprofiel zelf vergeet) terug in een nieuw venster."""
    pad = _cookiebestand(cfg)
    if not pad.exists():
        return
    try:
        cookies = json.loads(pad.read_text(encoding="utf-8"))
    except ValueError:
        return
    nu = time.time()
    geldig = [c for c in cookies if c.get("expires", -1) in (-1, None) or c["expires"] > nu]
    try:
        context.add_cookies(geldig)
    except Exception:
        for c in geldig:  # één ongeldige cookie mag de rest niet tegenhouden
            try:
                context.add_cookies([c])
            except Exception:
                pass


def inloggen(cfg: Config, url: str, max_seconden: int = 600, log=print) -> bool:
    """Opent een zichtbaar venster en wacht tot de gebruiker is ingelogd. True bij succes."""
    from playwright.sync_api import sync_playwright

    with _SLOT, sync_playwright() as p:
        context = _start_browser(p, _profiel(cfg), zichtbaar=True)
        laad_cookies(cfg, context)
        try:
            pagina = context.pages[0] if context.pages else context.new_page()
            pagina.goto(url, wait_until="domcontentloaded")
            log("Log in het geopende venster in bij Canvas. Het venster sluit vanzelf als het gelukt is.")
            einde = time.time() + max_seconden
            ronde = 0
            while time.time() < einde:
                if not context.pages:  # gebruiker heeft het venster gesloten
                    log("Inlogvenster gesloten.")
                    return False
                gelukt, uitleg = _controleer(context, url)
                if gelukt:
                    _bewaar_cookies(cfg, context)
                    log(f"Ingelogd bij Canvas: {uitleg}.")
                    # Werkt de sessie ook buiten de browser (nodig om bestanden op te halen)?
                    try:
                        naam = Canvas(url, sessie=_sessie_uit_cookies(cfg)).ik().get("name", "")
                        log(f"Koppeling werkt: Canvas kent je als {naam}.")
                    except Exception as e:
                        log(f"Canvas accepteert de sessie alleen vanuit de browser ({e}); Studiehulp haalt bestanden daarom via een onzichtbaar browservenster op.")
                        (_profiel(cfg) / "alleen-browser").write_text("1", encoding="utf-8")
                    return True
                if ronde % 5 == 0:  # elke ~10 s een regel in Activiteit, voor als het niet lukt
                    log(f"Wacht op inloggen… ({uitleg})")
                ronde += 1
                wacht(context)
            log("Inloggen duurde te lang; probeer het opnieuw.")
            return False
        finally:
            try:
                context.close()
            except Exception:
                pass


def _ververs_onzichtbaar(cfg: Config, url: str) -> bool:
    from playwright.sync_api import sync_playwright

    with _SLOT, sync_playwright() as p:
        context = _start_browser(p, _profiel(cfg), zichtbaar=False)
        laad_cookies(cfg, context)
        try:
            pagina = context.new_page()
            pagina.goto(url, wait_until="domcontentloaded", timeout=45000)
            einde = time.time() + 30
            while time.time() < einde:  # SSO-doorverwijzingen afwachten
                if _ingelogd(context, url):
                    _bewaar_cookies(cfg, context)
                    return True
                wacht(context)
            return False
        finally:
            context.close()


def _sessie_uit_cookies(cfg: Config) -> requests.Session:
    s = requests.Session()
    pad = _cookiebestand(cfg)
    if pad.exists():
        for c in json.loads(pad.read_text(encoding="utf-8")):
            s.cookies.set(c["name"], c["value"], domain=c.get("domain", ""), path=c.get("path", "/"))
    return s


def canvas_sessie(cfg: Config, url: str, mag_verversen: bool = True) -> Canvas:
    token = haal_token(url)
    if token:
        return Canvas(url, token=token)
    cv = Canvas(url, sessie=_sessie_uit_cookies(cfg))
    try:
        cv.ik()
        return cv
    except (NietIngelogd, requests.HTTPError):
        pass
    if mag_verversen and _ververs_onzichtbaar(cfg, url):
        cv = Canvas(url, sessie=_sessie_uit_cookies(cfg))
        cv.ik()
        return cv
    raise NietIngelogd("Niet (meer) ingelogd bij Canvas. Klik op 'Inloggen bij Canvas'.")


class _BrowserAntwoord:
    """Lijkt genoeg op requests.Response voor Canvas._json/_alle/get."""

    def __init__(self, status: int, tekst: str, link: str | None):
        self.status_code, self.text = status, tekst
        self.ok = 200 <= status < 400
        self.links = {l.get("rel"): l for l in requests.utils.parse_header_links(link)} if link else {}

    def raise_for_status(self) -> None:
        if not self.ok:
            raise requests.HTTPError(f"HTTP {self.status_code}")


_JS_FETCH = """async (url) => {
  const r = await fetch(url, {credentials: 'same-origin', headers: {'Accept': 'application/json'}});
  return [r.status, await r.text(), r.headers.get('Link')];
}"""

_JS_KLIK = """(url) => { const a = document.createElement('a'); a.href = url; a.download = '';
  document.body.appendChild(a); a.click(); a.remove(); }"""


class BrowserSessie:
    """Voert Canvas-verzoeken uit vanuit een (onzichtbare) Canvas-pagina, voor als Canvas
    verzoeken van buiten de browser weigert."""

    def __init__(self, pagina):
        self.pagina = pagina
        self.headers: dict = {}

    def get(self, url: str, params: dict | None = None, timeout: int = 30, stream: bool = False):
        if params:
            url += ("&" if "?" in url else "?") + urlencode(params, doseq=True)
        status, tekst, link = self.pagina.evaluate(_JS_FETCH, url)
        return _BrowserAntwoord(status, tekst, link)

    def download(self, url: str, doel: Path) -> None:
        with self.pagina.expect_download(timeout=0) as info:
            self.pagina.evaluate(_JS_KLIK, url)
        info.value.save_as(str(doel))


@contextmanager
def canvas_verbinding(cfg: Config, url: str):
    """Geeft een werkende Canvas-verbinding: via token of cookies als dat kan, anders via een onzichtbare browser."""
    try:
        yield canvas_sessie(cfg, url, mag_verversen=False)
        return
    except NietIngelogd:
        pass
    from playwright.sync_api import sync_playwright

    with _SLOT, sync_playwright() as p:
        context = _start_browser(p, _profiel(cfg), zichtbaar=False)
        try:
            laad_cookies(cfg, context)
            pagina = context.new_page()
            pagina.goto(url, wait_until="domcontentloaded", timeout=45000)
            einde, gelukt = time.time() + 30, False
            while time.time() < einde and not gelukt:  # eventuele SSO-doorverwijzingen afwachten
                gelukt = _controleer(context, url)[0]
                if not gelukt:
                    wacht(context)
            if not gelukt:
                raise NietIngelogd("Niet (meer) ingelogd bij Canvas. Klik op 'Inloggen bij Canvas'.")
            _bewaar_cookies(cfg, context)
            (_profiel(cfg) / "alleen-browser").write_text("1", encoding="utf-8")
            yield Canvas(url, sessie=BrowserSessie(pagina))
        finally:
            context.close()


_DELIVERY_RE = None


def _ids_uit_inhoud(html: str) -> list[str]:
    """Delivery-id's in de broncode van een Panopto-speler (bijv. "DeliveryId":"…")."""
    import re
    global _DELIVERY_RE
    if _DELIVERY_RE is None:
        _DELIVERY_RE = re.compile(r'(?:deliveryid|sessionid|delivery_id|session_id)["\']?\s*[:=]\s*["\']?'
                                  r'([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})', re.I)
    return list(dict.fromkeys(m.lower() for m in _DELIVERY_RE.findall(html or "")))


def panopto_via_browser(cfg: Config, url: str, plekken: list[dict], log=print,
                        max_plekken: int = 80, wachttijd: float = 12.0) -> list[tuple[dict, dict[str, str]]]:
    """Opent Canvas-pagina's met een ingesloten externe tool in een onzichtbare browser en kijkt welke
    Panopto-video('s) daarin laden. Geeft per bekeken plek (plek, {delivery-id: basis-url})."""
    from playwright.sync_api import sync_playwright
    from .panopto import basis_url, panopto_ids_in

    if not plekken:
        return []
    resultaten: list[tuple[dict, dict[str, str]]] = []
    with _SLOT, sync_playwright() as p:
        context = _start_browser(p, _profiel(cfg), zichtbaar=False)
        try:
            laad_cookies(cfg, context)
            pagina = context.new_page()
            for plek in plekken[:max_plekken]:
                try:
                    pagina.goto(plek["url"], wait_until="domcontentloaded", timeout=45000)
                except Exception as e:
                    log(f"  Kon {plek.get('hint') or plek['url']} niet openen: {str(e).splitlines()[0][:120]}")
                    continue
                einde, vorig, hier = time.time() + wachttijd, -1, {}
                while time.time() < einde:
                    pagina.wait_for_timeout(1500)
                    for frame in pagina.frames:
                        try:
                            adres = frame.url or ""
                        except Exception:
                            continue
                        for basis, vid in panopto_ids_in(adres):
                            hier.setdefault(vid, basis)
                        if "panopto" in adres.lower():
                            try:
                                for vid in _ids_uit_inhoud(frame.content()):
                                    hier.setdefault(vid, basis_url(adres))
                            except Exception:
                                pass
                    if hier and len(hier) == vorig:
                        break     # niets nieuws meer bij twee keer kijken
                    vorig = len(hier)
                resultaten.append((plek, hier))
                if not hier:
                    log(f"  Geen Panopto-video gevonden in: {plek.get('hint') or plek['url']}")
            _bewaar_cookies(cfg, context)
        finally:
            context.close()
    return resultaten


def los_lti_op(cfg: Config, con, url: str, plekken: list[dict], log=print) -> list[dict]:
    """Als panopto_via_browser, maar onthoudt per Canvas-plek welke video's erin zitten, zodat elke plek
    maar één keer in de browser geopend hoeft te worden. Plekken zonder resultaat worden na een week opnieuw geprobeerd."""
    from datetime import datetime, timedelta
    uit, nieuw = [], []
    for plek in plekken:
        r = con.execute("SELECT waarde FROM meta WHERE sleutel = ?", (f"lti_plek:{plek['url']}",)).fetchone()
        if r:
            data = json.loads(r["waarde"])
            # Pagina's met video's elke 3 dagen opnieuw bekijken (er kunnen clips bij komen), lege pagina's wekelijks.
            if datetime.fromisoformat(data["tijd"]) > datetime.now() - timedelta(days=3 if data["ids"] else 7):
                uit += [{"id": vid, "basis": basis, "context": plek.get("context", ""), "hint": plek.get("hint", "")}
                        for vid, basis in data["ids"]]
                continue
        nieuw.append(plek)
    if nieuw:
        log(f"{len(nieuw)} Canvas-pagina('s) met ingesloten video openen in een onzichtbare browser…")
        for plek, hier in panopto_via_browser(cfg, url, nieuw[:80], log):
            uit += [{"id": vid, "basis": basis, "context": plek.get("context", ""), "hint": plek.get("hint", "")}
                    for vid, basis in hier.items()]
            con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES (?, ?)",
                        (f"lti_plek:{plek['url']}", json.dumps({"tijd": datetime.now().isoformat(timespec="seconds"),
                                                               "ids": list(map(list, hier.items()))})))
        con.commit()
        if len(nieuw) > 80:
            log(f"Nog {len(nieuw) - 80} pagina('s) te bekijken; die volgen bij de volgende keer ophalen.")
    return uit


def status(cfg: Config, url: str) -> dict:
    """Controle voor de app. Opent alleen een onzichtbare browser als Canvas eerder alleen zo werkte."""
    if not url:
        return {"ingelogd": False, "reden": "geen adres"}
    try:
        naam = canvas_sessie(cfg, url, mag_verversen=False).ik().get("name", "")
        return {"ingelogd": True, "naam": naam}
    except requests.ConnectionError:
        return {"ingelogd": False, "reden": "Canvas is niet bereikbaar. Controleer je internetverbinding en het adres."}
    except Exception as e:
        reden = str(e)
    if (_profiel(cfg) / "alleen-browser").exists() or _cookiebestand(cfg).exists():
        if not _SLOT.acquire(blocking=False):
            return {"ingelogd": False, "reden": "bezig met inloggen of ophalen"}
        _SLOT.release()
        try:
            with canvas_verbinding(cfg, url) as cv:
                return {"ingelogd": True, "naam": cv.ik().get("name", "") + " (via browser)"}
        except Exception as e:
            reden = str(e)
    return {"ingelogd": False, "reden": reden}

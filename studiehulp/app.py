"""De Studiehulp-app: lokale webserver (alleen bereikbaar vanaf je eigen computer) plus een venster.

Start met `studiehulp-app` (of het bureaubladpictogram). Draait al een exemplaar, dan opent alleen
het venster opnieuw. De verwerking loopt door als je het venster sluit; afsluiten kan via de knop
'Afsluiten' in de app.
"""


import html
import json
import os
import re
import shutil
from html import escape as html_escape
import sqlite3
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

POORT = 8765


class Schil:
    """Alles rond de app 'van buiten': het systeemvakpictogram, Windows-meldingen en het venster."""

    def __init__(self):
        self.icoon = None          # pystray-pictogram (als beschikbaar)
        self.uitleg_gegeven = False

    def melding(self, tekst: str, titel: str = "Collegio") -> None:
        if self.icoon is not None:
            try:
                self.icoon.notify(tekst, titel)
            except Exception:
                pass

    def zet_titel(self, tekst: str) -> None:
        if self.icoon is not None:
            try:
                self.icoon.title = tekst[:120]
            except Exception:
                pass

    def stop(self) -> None:
        """Echt afsluiten: venster(s) dicht, pictogram weg, proces stoppen."""
        sluit_vensters()
        if self.icoon is not None:
            try:
                self.icoon.stop()
            except Exception:
                pass
        os._exit(0)


SCHIL = Schil()
ADRES = f"http://127.0.0.1:{POORT}"
STATIC = Path(__file__).parent / "static"
PLUGINS_SCHAKELBAAR = {"planning", "rooster", "leren", "duel"}


def plugins_uit(c) -> set[str]:
    """Plugins die de gebruiker onder Plugins heeft uitgezet."""
    try:
        r = c.execute("SELECT waarde FROM meta WHERE sleutel = 'plugins_uit'").fetchone()
        return set(json.loads(r[0])) & PLUGINS_SCHAKELBAAR if r else set()
    except Exception:  # noqa: BLE001
        return set()


def _maak_app():
    import markdown as md

    from .veilig import schoon_html
    from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
    from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

    from . import canvas as canvasmod
    from . import canvas_browser, db, materiaal, pipeline, veilig
    from .config import AUDIO_EXT, SLIDE_EXT, STANDAARD_JARGON, TOETS_EXT, TOETS_MAP, laad_config, zet_canvas_url
    from .pipeline import vermoedelijk_ander_vak
    from .worker import Verwerker

    cfg = laad_config()
    start_stempel = code_stempel()
    verwerker = Verwerker(cfg)

    from . import ontwikkelaar as ontw
    from . import plugins as plg

    def is_ontwikkelaar(c=None) -> dict | None:
        """De geldige ontwikkelaarssleutel, of None."""
        eigen = c is None
        c = c or con()
        try:
            r = c.execute("SELECT waarde FROM meta WHERE sleutel = 'ontwikkelaar_sleutel'").fetchone()
            if not r:
                return None
            try:
                return ontw.lees_ontwikkelaarssleutel(r[0], plg.ingetrokken_sleutels(c))
            except ValueError:
                return None
        finally:
            if eigen:
                c.close()

    def plugin_melding(tekst: str) -> None:
        SCHIL.melding(tekst)

    def gebeurtenis(naam: str, **data) -> None:
        try:
            c = con()
            try:
                plg.gebeurtenis(naam, c, cfg.basis, plugin_melding, log=verwerker.melding,
                                ontwikkelaar=is_ontwikkelaar(c) is not None, **data)
            finally:
                c.close()
        except Exception as e:  # noqa: BLE001
            print("Gebeurtenis", naam, e)

    def bij_klaar(bron: dict) -> None:
        if bron.get("soort") == "audio":
            SCHIL.melding(f"{bron['code']} {bron['titel']} is uitgeschreven en klaar voor Claude.")
            vaknaam = ""
            try:
                c = con()
                try:
                    r = c.execute("SELECT v.naam FROM vakken v JOIN bronnen b ON b.vak_id = v.id WHERE b.id = ?", (bron.get("id"),)).fetchone()
                    vaknaam = r[0] if r else ""
                finally:
                    c.close()
            except Exception:  # noqa: BLE001
                pass
            gebeurtenis("college_binnen", vak=vaknaam, titel=bron.get("titel", ""), code=bron.get("code", ""))
    verwerker.bij_klaar = bij_klaar
    verwerker.start()
    staat = {"laatste_ophalen": None}
    # Live: waar het ophalen nu mee bezig is, en bij welke dienst je bent uitgelogd.
    activiteit: dict = {"stap": "", "vak": "", "download": None, "regels": []}
    uitgelogd: dict[str, str] = {}

    def zet_uitgelogd(dienst: str, ja: bool) -> None:
        naam = {"canvas": "Canvas", "panopto": "Panopto"}[dienst]
        if ja and dienst not in uitgelogd:
            uitgelogd[dienst] = time.strftime("%H:%M")
            SCHIL.melding(f"Je bent uitgelogd bij {naam}. Open Collegio en log opnieuw in, anders komen er "
                          "geen nieuwe colleges en bestanden binnen.", "Collegio: opnieuw inloggen")
        elif not ja:
            uitgelogd.pop(dienst, None)

    from . import panopto as _pp

    def _dl(d):
        activiteit["download"] = d
    _pp.VOORTGANG = _dl
    app = FastAPI(title="Collegio", docs_url=None, redoc_url=None)
    taken: dict[str, str] = {}  # naam -> status, voor achtergrondtaken (inloggen, ophalen, download)

    toegestaan = {f"127.0.0.1:{POORT}", f"localhost:{POORT}"}
    # Collegio laadt nooit iets van buiten: ook CSS uit een thema of een paneel dat zichzelf wegstuurt, kan niets lekken.
    # frame-src 'self' houdt panelen binnen Collegio; afbeeldingen van de winkel lopen via /api/winkel/icoon.
    PAGINA_CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                  "img-src 'self' data:; font-src 'self' data:; media-src 'self'; connect-src 'self'; frame-src 'self'; "
                  "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self'")

    @app.middleware("http")
    async def alleen_lokaal(request: Request, call_next):
        # Beschermt tegen andere websites die je lokale server proberen aan te spreken.
        if request.headers.get("host") not in toegestaan:
            return Response("Niet toegestaan", status_code=403)
        origin = request.headers.get("origin")
        if request.method != "GET" and origin and origin.split("://", 1)[-1] not in toegestaan:
            return Response("Niet toegestaan", status_code=403)
        antwoord = await call_next(request)
        pad = request.url.path
        if pad.startswith("/plugin-bestand/"):
            # bestanden van plugins: nooit als eigen pagina met de rechten van Collegio
            antwoord.headers["Content-Security-Policy"] = "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
            antwoord.headers["X-Content-Type-Options"] = "nosniff"
        elif not pad.startswith("/plugin-paneel/") and "text/html" in antwoord.headers.get("content-type", ""):
            antwoord.headers.setdefault("Content-Security-Policy", PAGINA_CSP)
            antwoord.headers["X-Content-Type-Options"] = "nosniff"
            antwoord.headers["Referrer-Policy"] = "no-referrer"
        return antwoord

    def con() -> sqlite3.Connection:
        return db.verbind(cfg.db_pad)

    try:
        _c = con()
        try:
            if not _c.execute("SELECT 1 FROM meta WHERE sleutel = 'reset_niet_beschikbaar_1'").fetchone():
                _c.execute("DELETE FROM panopto_sessies WHERE gedownload LIKE 'niet beschikbaar%'")
                _c.execute("INSERT INTO meta (sleutel, waarde) VALUES ('reset_niet_beschikbaar_1', '1')")
                _c.commit()
        finally:
            _c.close()
    except Exception:
        pass

    # Eenmalig: bureaublad-snelkoppeling het nieuwe logo geven (Windows)
    if sys.platform == "win32":
        def _logo_snelkoppeling():
            try:
                _c = con()
                try:
                    if _c.execute("SELECT 1 FROM meta WHERE sleutel = 'logo_snelkoppeling_5'").fetchone():
                        return
                    installeer_starter()
                    from .cli import cmd_snelkoppeling
                    cmd_snelkoppeling(None, cfg)
                    _oud = autostart_pad()
                    if _oud is not None and (_oud.exists() or _oud.with_name("Studiehulp.lnk").exists()):
                        zet_autostart(True)   # naar Collegio.exe
                        _oud.with_name("Studiehulp.lnk").unlink(missing_ok=True)
                    _c.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('logo_snelkoppeling_5', '1')")
                    _c.commit()
                finally:
                    _c.close()
            except BaseException:
                pass
        threading.Thread(target=_logo_snelkoppeling, daemon=True).start()

    # Eenmalig bij de overstap naar een neutrale kern: wie al rechtenstof heeft, krijgt het pakket Rechten.
    try:
        _c = con()
        try:
            if not _c.execute("SELECT 1 FROM meta WHERE sleutel = 'rechten_overstap'").fetchone():
                if plg.heeft_rechtenmateriaal(_c) and not (plg.mappen(cfg.basis)["plugins"] / plg.RECHTEN_PAKKET).exists():
                    plg.installeer_meegeleverd(_c, cfg.basis, plg.RECHTEN_PAKKET)
                _c.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('rechten_overstap', '1')")
                _c.commit()
        finally:
            _c.close()
    except Exception as e:  # noqa: BLE001
        print(f"Overstap pakket Rechten: {e}", file=sys.stderr)

    # Eenmalige import van een planning die als bestand is klaargezet (planning-import.json in de datamap).
    try:
        import json as _json
        from . import planning as _plan
        _imp = cfg.basis / "planning-import.json"
        if _imp.exists():
            _c = con()
            try:
                _plan.sla_op(_c, _json.loads(_imp.read_text(encoding="utf-8")), vervang=True)
            finally:
                _c.close()
            _imp.replace(_imp.with_name("planning-import.geimporteerd.json"))
    except Exception as _e:  # noqa: BLE001 - de app moet altijd starten
        print("Planning importeren mislukt:", _e)

    def achtergrond(naam: str, functie) -> None:
        if taken.get(naam) == "bezig":
            raise HTTPException(409, "Deze taak loopt al.")
        taken[naam] = "bezig"

        def run():
            try:
                functie()
                taken[naam] = "klaar"
            except Exception as e:
                verwerker.melding(f"{naam}: {e}")
                taken[naam] = f"fout: {e}"
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------ markdown met klikbare verwijzingen
    HAAK = re.compile(r"\[([^\[\]<>]*?" + db.CODE_PATROON.replace("T\\d+", "\\bT\\d+\\b") + r"[^\[\]<>]*?)\]", re.IGNORECASE)
    CODE_IN_STUK = re.compile(db.CODE_PATROON.replace("T\\d+", "\\bT\\d+\\b"), re.IGNORECASE)

    def link_verwijzingen(h: str) -> str:
        def vervang(m: re.Match) -> str:
            delen = []
            for stuk in re.split(r"(;|,)", m.group(1)):
                if CODE_IN_STUK.search(stuk):
                    s = stuk.strip()
                    delen.append(f'<a href="#" class="ref" data-ref="{html.escape(s)}">{html.escape(s)}</a>')
                else:
                    delen.append(stuk)
            return '<span class="refs">' + "".join(delen) + "</span>"
        return HAAK.sub(vervang, h)

    def render(tekst: str) -> str:
        # Een 'Aanvulling'- of 'Tentamentip'-blok direct na een ander citaatblok zou samensmelten; houd ze apart.
        tekst = re.sub(r"(\n>[^\n]*)\n\s*\n(?=> \*\*(?:Aanvulling|Tentamentip))", r"\1\n\n<!-- -->\n\n", tekst)
        h = md.markdown(tekst, extensions=["tables", "sane_lists", "fenced_code", "nl2br"])
        # Aanvullingen van Claude en tentamentips krijgen een eigen opmaak
        h = re.sub(r"<blockquote>(\s*<p><strong>Aanvulling)", r'<blockquote class="aanvulling">\1', h)
        h = re.sub(r"<blockquote>(\s*<p><strong>Tentamentip)", r'<blockquote class="tip">\1', h)
        return link_verwijzingen(schoon_html(h))   # eerst opschonen: losse HTML uit een samenvatting mag geen script zijn

    # ------------------------------------------------------------ algemeen
    @app.get("/", response_class=HTMLResponse)
    def index():
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/favicon.ico")
    def favicon():
        from fastapi.responses import FileResponse
        return FileResponse(STATIC / "logo.ico", media_type="image/x-icon")

    @app.get("/logo.png")
    def logo_png():
        from fastapi.responses import FileResponse
        return FileResponse(STATIC / "logo-256.png", media_type="image/png")

    @app.get("/logo-{maat}.png")
    def logo_maat(maat: int):
        from fastapi.responses import FileResponse
        if maat not in (16, 32, 64, 256):
            raise HTTPException(404, "Niet gevonden")
        return FileResponse(STATIC / f"logo-{maat}.png", media_type="image/png")

    @app.get("/logo.svg")
    def logo_svg():
        from fastapi.responses import FileResponse
        return FileResponse(STATIC / "logo.svg", media_type="image/svg+xml")

    @app.get("/fonts/{naam}")
    def lettertype(naam: str):
        from fastapi.responses import FileResponse
        pad = STATIC / "fonts" / Path(naam).name
        if pad.suffix != ".woff2" or not pad.exists():
            raise HTTPException(404, "Niet gevonden")
        return FileResponse(pad, media_type="font/woff2", headers={"Cache-Control": "max-age=604800"})

    # ------------------------------------------------------------ hardware
    @app.get("/api/hardware")
    def hardware_check(opnieuw: bool = False):
        from . import hardware
        r = hardware.check(opnieuw)
        return {**r, "gebruikt": hardware.instellingen(cfg)}

    def _plugins_starten() -> None:
        nieuwe_dag = False
        try:
            c = con()
            try:
                plg.laad_code(c, cfg.basis, is_ontwikkelaar(c) is not None, plugin_melding, log=verwerker.melding)
                vandaag = time.strftime("%Y-%m-%d")
                r = c.execute("SELECT waarde FROM meta WHERE sleutel = 'laatste_dagstart'").fetchone()
                if not r or r[0] != vandaag:
                    nieuwe_dag = True
                    c.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('laatste_dagstart', ?)", (vandaag,))
                    c.commit()
            finally:
                c.close()
        except Exception as e:  # noqa: BLE001
            print("Plugins laden:", e)
        try:   # noodrem: geblokkeerde plugins meteen uitzetten (alleen met een ondertekende index)
            w = plg.winkel(cfg)
            c = con()
            try:
                for naam in plg.pas_blokkades_toe(c, cfg.basis, w.get("geblokkeerd", [])):
                    SCHIL.melding(f"De plugin {naam} is uitgezet, omdat er een probleem mee is gemeld. Kijk onder Plugins.")
            finally:
                c.close()
        except Exception:  # noqa: BLE001 - geen internet of winkel nog leeg
            pass
        gebeurtenis("app_gestart")
        if nieuwe_dag:
            gebeurtenis("dagstart", datum=time.strftime("%Y-%m-%d"))
    threading.Thread(target=_plugins_starten, daemon=True, name="plugins").start()

    from . import hardware as _hw
    threading.Thread(target=_hw.check, daemon=True).start()   # hardwarecheck vooraf, zodat de eerste transcriptie niet wacht

    # ------------------------------------------------------------ plugins
    plugin_verzoek: dict = {"id": None}

    @app.get("/api/plugins")
    def plugins_lijst():
        c = con()
        try:
            dev = is_ontwikkelaar(c)
            return {"uit": sorted(plugins_uit(c)), "ingebouwd": plg.INGEBOUWD,
                    "lijst": plg.lijst(c, cfg.basis, ontwikkelaar=dev is not None),
                    "ontwikkelaar": dev, "veilige_modus": plg.veilige_modus_actief("app"),
                    "api": plg.COLLEGIO_API, "winkel": plg.winkel_url(cfg),
                    "panelen": plg.panelen(c, cfg.basis, dev is not None),
                    "indeling": plg.indeling(c, cfg.basis, dev is not None),
                    "rechten": plg.pakket_actief(c, cfg.basis),
                    "meegeleverd": [{k: v for k, v in x.items() if k != "pad"} for x in plg.meegeleverd()],
                    "voorwaarden": {"versie": plg.VOORWAARDEN_VERSIE, "akkoord": voorwaarden_akkoord(c),
                                    "url": (plg.winkel_repo(cfg) or "https://github.com/collegio-app/collegio-plugins") + "/blob/main/VOORWAARDEN.md"}}
        finally:
            c.close()

    def voorwaarden_akkoord(c) -> bool:
        r = c.execute("SELECT waarde FROM meta WHERE sleutel = 'plugin_voorwaarden'").fetchone()
        return bool(r) and r[0] == plg.VOORWAARDEN_VERSIE

    def _eis_voorwaarden() -> None:
        c = con()
        try:
            if not voorwaarden_akkoord(c):
                raise HTTPException(428, "Ga eerst akkoord met de voorwaarden voor plugins.")
        finally:
            c.close()

    @app.post("/api/plugins/voorwaarden")
    def plugin_voorwaarden(data: dict):
        if str(data.get("versie")) != plg.VOORWAARDEN_VERSIE:
            raise HTTPException(400, "Deze voorwaarden zijn verouderd; herlaad de pagina.")
        c = con()
        try:
            c.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('plugin_voorwaarden', ?)", (plg.VOORWAARDEN_VERSIE,))
            c.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('plugin_voorwaarden_datum', ?)", (time.strftime("%Y-%m-%d %H:%M"),))
            c.commit()
        finally:
            c.close()
        return {"ok": True}

    def _plugin_actie(functie, *args):
        c = con()
        try:
            return functie(c, *args)
        except plg.VervangVraag as e:
            raise HTTPException(409, str(e))
        except plg.PluginFout as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    @app.post("/api/plugins/{pid}/aan")
    def plugin_aan(pid: str, data: dict):
        _plugin_actie(lambda c: plg.zet_aan(c, cfg.basis, pid, bool(data.get("aan"))))
        return {"ok": True, "herstart": bool(plg._manifest(cfg.basis, pid).get("code"))}

    @app.post("/api/plugins/{pid}/instellingen")
    def plugin_instellingen(pid: str, data: dict):
        return _plugin_actie(lambda c: plg.zet_instellingen(c, cfg.basis, pid, dict(data.get("waarden") or {})))

    @app.get("/api/vertaling")
    def vertaling_ophalen():
        c = con()
        try:
            return plg.vertaling(c, cfg.basis, is_ontwikkelaar(c) is not None)
        finally:
            c.close()

    # ---- 1.3: eigen opslag, vrije indeling en ontwikkelgereedschap (alleen via de brug van een paneel)
    @app.get("/api/plugins/{pid}/opslag")
    def plugin_opslag(pid: str):
        return _plugin_actie(lambda c: plg.lees_opslag(cfg.basis, pid))

    @app.post("/api/plugins/{pid}/opslag")
    def plugin_bewaar(pid: str, data: dict):
        _plugin_actie(lambda c: plg.bewaar_opslag(cfg.basis, pid, data.get("sleutel"), data.get("waarde")))
        return {"ok": True}

    @app.get("/api/plugins/{pid}/indeling")
    def plugin_indeling(pid: str):
        c = con()
        try:
            dev = is_ontwikkelaar(c) is not None
            info = plg.staat(c).get(pid, {})
            namen = {p_["naam"]: p_["titel"] for p_ in plg.indeling(c, cfg.basis, dev)["panelen"]}
            return {"eigen": info.get("indeling_vrij") or {}, "samen": plg.indeling(c, cfg.basis, dev),
                    "blokken": sorted(plg.DASH_BLOKKEN), "verbergbaar": sorted(plg.DASH_VERBERGBAAR),
                    "zones": ["boven", "hoofd", "zij", "onder"], "panelen": namen,
                    "menu_verbergbaar": sorted(plg.MENU_VERBERGBAAR),
                    "menu_volgorde": ["dashboard", "planning", "leren", "vakken", "panelen", "plugins", "instellingen"],
                    "paginabreedtes": ["smal", "normaal", "breed", "vol"]}
        finally:
            c.close()

    @app.post("/api/plugins/{pid}/indeling")
    def plugin_zet_indeling(pid: str, data: dict):
        return _plugin_actie(lambda c: plg.zet_vrije_indeling(c, cfg.basis, pid, dict(data.get("indeling") or {}),
                                                              is_ontwikkelaar(c) is not None))

    def _alleen_dev():
        c = con()
        try:
            if is_ontwikkelaar(c) is None:
                raise HTTPException(403, "Dit werkt alleen als de ontwikkelaarsmodus aan staat.")
        finally:
            c.close()

    @app.get("/api/ontwikkelaar/gebeurtenissen")
    def dev_gebeurtenissen():
        _alleen_dev()
        return {"log": list(reversed(plg.LOGBOEK)), "soorten": plg.GEBEURTENISSEN}

    @app.post("/api/ontwikkelaar/gebeurtenis")
    def dev_gebeurtenis(data: dict):
        _alleen_dev()
        naam = str(data.get("naam") or "")
        if naam not in plg.GEBEURTENISSEN:
            raise HTTPException(400, "Onbekende gebeurtenis")
        gebeurtenis(naam, **{k: str(v)[:200] for k, v in dict(data.get("data") or {}).items() if k in ("vak", "titel", "aantal")})
        return {"ok": True}

    @app.post("/api/ontwikkelaar/controleer")
    def dev_controleer(data: dict):
        _alleen_dev()
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            map_ = Path(d) / "plugin"
            map_.mkdir()
            (map_ / "plugin.json").write_text(str(data.get("tekst") or ""), encoding="utf-8")
            man, fouten, waarsch = plg.controleer(map_)
        return {"fouten": fouten, "waarschuwingen": waarsch, "naam": (man or {}).get("naam")}

    @app.delete("/api/plugins/{pid}")
    def plugin_verwijder(pid: str):
        _plugin_actie(lambda c: plg.verwijder(c, cfg.basis, pid))
        return {"ok": True}

    @app.post("/api/plugins/{pid}/terug")
    def plugin_terug(pid: str):
        m = _plugin_actie(lambda c: plg.zet_terug(c, cfg.basis, pid))
        return {"versie": m.get("versie")}

    @app.post("/api/plugins/installeren")
    async def plugin_installeren(bestand: UploadFile = File(...), vervang: bool = False):
        _eis_voorwaarden()
        data = await bestand.read()
        m = _plugin_actie(lambda c: plg.installeer_pakket(c, cfg.basis, data, bron="bestand",
                                                          mag_code=is_ontwikkelaar(c) is not None, vervang=vervang))
        return {"id": m["id"], "naam": m["naam"], "code": bool(m.get("code"))}

    @app.get("/api/winkel")
    def winkel_lijst(vers: bool = False):
        try:
            w = plg.winkel(cfg, vers)
        except plg.PluginFout as e:
            return {"fout": str(e), "plugins": []}
        c = con()
        try:
            s = plg.staat(c)
            uit = plg.pas_blokkades_toe(c, cfg.basis, w.get("geblokkeerd", []))
        finally:
            c.close()
        for naam in uit:
            SCHIL.melding(f"De plugin {naam} is uitgezet, omdat er een probleem mee is gemeld. Kijk onder Plugins.")
        w = {**w, "plugins": [dict(p) for p in w["plugins"]]}   # de bewaarde winkelindex zelf niet aanpassen
        for p in w["plugins"]:
            p["geinstalleerd"] = s.get(p["id"], {}).get("versie")
            if p.get("icoon"):
                p["icoon"] = f"/api/winkel/icoon/{p['id']}"   # via Collegio: de pagina zelf haalt niets van buiten
        return w

    _ICONEN: dict[str, tuple[bytes, str]] = {}

    @app.get("/api/winkel/icoon/{pid}")
    def winkel_icoon(pid: str):
        """Het icoon van een plugin in de winkel. Alleen van de winkel zelf, alleen echte afbeeldingen, klein."""
        import requests
        from urllib.parse import urlparse
        if pid not in _ICONEN:
            try:
                w = plg.winkel(cfg)
            except plg.PluginFout:
                raise HTTPException(404, "Niet gevonden")
            p = next((x for x in w["plugins"] if x["id"] == pid), None)
            url = str((p or {}).get("icoon") or "")
            if not url or urlparse(url).netloc != urlparse(plg.winkel_url(cfg)).netloc or urlparse(url).scheme != "https":
                raise HTTPException(404, "Niet gevonden")
            try:
                r = requests.get(url, timeout=10, stream=True)
                data = r.raw.read(300_000, decode_content=True)
            except Exception:
                raise HTTPException(404, "Niet gevonden") from None
            soort = {b"\x89PNG": "image/png", b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp", b"GIF8": "image/gif"}
            mime = next((m for k, m in soort.items() if data.startswith(k)), None)
            if not r.ok or not mime or len(data) >= 300_000:
                raise HTTPException(404, "Niet gevonden")
            _ICONEN[pid] = (data, mime)
        data, mime = _ICONEN[pid]
        return Response(data, media_type=mime, headers={"Cache-Control": "max-age=86400", "X-Content-Type-Options": "nosniff"})

    @app.post("/api/winkel/installeren")
    def winkel_installeren(data: dict):
        _eis_voorwaarden()
        pid = str(data.get("id") or "")
        try:
            m = _plugin_actie(lambda c: plg.installeer_uit_winkel(c, cfg, pid, mag_code=is_ontwikkelaar(c) is not None))
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001 - netwerk
            raise HTTPException(502, f"Downloaden lukte niet: {e}")
        plugin_verzoek["id"] = None
        return {"id": m["id"], "naam": m["naam"], "code": bool(m.get("code"))}

    @app.post("/api/plugins/verzoek")
    def plugin_verzoek_zet(data: dict):
        """Van een 'Installeren'-knop op de winkelwebsite (collegio://installeren?id=...)."""
        pid = str(data.get("id") or "")
        if plg.ID_RE.match(pid):
            plugin_verzoek["id"] = pid
            open_venster()
        return {"ok": True}

    @app.post("/api/plugins/verzoek/weg")
    def plugin_verzoek_weg():
        plugin_verzoek["id"] = None
        return {"ok": True}

    @app.post("/api/plugins/herladen")
    def plugins_herladen():
        c = con()
        try:
            geladen = plg.laad_code(c, cfg.basis, is_ontwikkelaar(c) is not None, plugin_melding, log=verwerker.melding)
        finally:
            c.close()
        return {"geladen": geladen, "fouten": plg.LAADFOUTEN}

    @app.get("/api/plugins/kaarten")
    def plugin_kaarten():
        c = con()
        try:
            return plg.kaarten(c, cfg.basis, is_ontwikkelaar(c) is not None)
        finally:
            c.close()

    @app.get("/plugin-paneel/{pid}/{paneel}")
    def plugin_paneel(pid: str, paneel: str):
        """Een paneel van een plugin: eigen HTML en JavaScript, maar afgeschermd. Geen internet, geen formulieren,
        geen pop-ups en geen toegang tot Collegio zelf; alleen via de brug (collegio-paneel.js) en binnen de rechten."""
        from fastapi.responses import HTMLResponse as _HTML
        c = con()
        try:
            gevonden = next((x for x in plg.panelen(c, cfg.basis, is_ontwikkelaar(c) is not None)
                             if x["plugin"] == pid and x["id"] == paneel), None)
        finally:
            c.close()
        map_ = plg._map_van(cfg.basis, pid)
        if not gevonden or not map_:
            raise HTTPException(404, "Dit paneel bestaat niet of de plugin staat uit.")
        doel = (map_ / gevonden["bestand"]).resolve()
        if not plg.binnen(map_, doel) or not doel.is_file():
            raise HTTPException(404, "Niet gevonden")
        eigen = f"{ADRES}/plugin-bestand/{pid}/"
        csp = ("default-src 'none'; "
               f"script-src 'unsafe-inline' {eigen} {ADRES}/collegio-paneel.js; "
               f"style-src 'unsafe-inline' {eigen}; img-src data: {eigen}; font-src {eigen}; "
               "connect-src 'none'; form-action 'none'; base-uri 'none'; frame-src 'none'; object-src 'none'; "
               "sandbox allow-scripts")
        return _HTML(doel.read_text(encoding="utf-8", errors="replace"),
                     headers={"Content-Security-Policy": csp, "X-Content-Type-Options": "nosniff",
                              "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})

    @app.get("/vertaal.js")
    def vertaal_js():
        from fastapi.responses import FileResponse
        return FileResponse(STATIC / "vertaal.js", media_type="text/javascript")

    @app.get("/collegio-paneel.js")
    def paneel_sdk():
        from fastapi.responses import FileResponse
        return FileResponse(STATIC / "collegio-paneel.js", media_type="text/javascript")

    @app.get("/thema.css")
    def thema_css():
        from fastapi.responses import Response
        c = con()
        try:
            css = plg.thema_css(c, cfg.basis, is_ontwikkelaar(c) is not None)
        finally:
            c.close()
        return Response(css, media_type="text/css", headers={"Cache-Control": "no-store"})

    @app.get("/plugin-bestand/{pid}/{rel:path}")
    def plugin_bestand(pid: str, rel: str):
        from fastapi.responses import FileResponse
        p = plg.plugin_bestand(cfg.basis, pid, rel)
        if not p:
            raise HTTPException(404, "Niet gevonden")
        return FileResponse(p)

    @app.post("/api/pakketten/{pid}/installeren")
    def pakket_installeren(pid: str):
        c = con()
        try:
            man = plg.installeer_meegeleverd(c, cfg.basis, pid)
        except plg.PluginFout as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()
        verwerker.melding(f"Pakket {man.get('naam', pid)} toegevoegd")
        return man

    # ------------------------------------------------------------ koppeling met Claude
    @app.get("/api/claude")
    def claude_stand():
        c = con()
        try:
            r = c.execute("SELECT waarde FROM meta WHERE sleutel = 'claude_koppeling'").fetchone()
        finally:
            c.close()
        return {"stand": r[0] if r and r[0] in ("aan", "lezen", "uit") else "aan"}

    @app.post("/api/claude")
    def claude_zet(data: dict):
        stand = str(data.get("stand") or "")
        if stand not in ("aan", "lezen", "uit"):
            raise HTTPException(400, "Kies aan, lezen of uit")
        c = con()
        try:
            c.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('claude_koppeling', ?)", (stand,))
            c.commit()
        finally:
            c.close()
        verwerker.melding(f"Koppeling met Claude: {dict(aan='aan', lezen='alleen lezen', uit='uit')[stand]}")
        return {"stand": stand}

    # ------------------------------------------------------------ ontwikkelaarsmodus
    @app.get("/api/ontwikkelaar")
    def ontwikkelaar_status():
        return {"actief": is_ontwikkelaar(), "ingericht": ontw.ingericht(), "beschikbaar": ontw.beschikbaar(),
                "aanvragen": (plg.winkel_repo(cfg) + "/issues/new?template=ontwikkelaar.yml") if plg.winkel_repo(cfg) else ""}

    @app.post("/api/ontwikkelaar")
    def ontwikkelaar_aan(data: dict):
        token = str(data.get("sleutel") or "").strip()
        c = con()
        try:
            try:
                g = ontw.lees_ontwikkelaarssleutel(token, plg.ingetrokken_sleutels(c))
            except ValueError as e:
                raise HTTPException(400, str(e))
            c.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('ontwikkelaar_sleutel', ?)", (token,))
            c.commit()
        finally:
            c.close()
        return {"actief": g}

    @app.delete("/api/ontwikkelaar")
    def ontwikkelaar_uit():
        c = con()
        try:
            c.execute("DELETE FROM meta WHERE sleutel = 'ontwikkelaar_sleutel'")
            c.commit()
        finally:
            c.close()
        return {"actief": None}

    def _alleen_ontwikkelaar():
        if not is_ontwikkelaar():
            raise HTTPException(403, "Alleen in de ontwikkelaarsmodus.")

    @app.post("/api/plugins/ontwikkel/nieuw")
    def ontwikkel_nieuw(data: dict):
        _alleen_ontwikkelaar()
        dev = is_ontwikkelaar() or {}
        try:
            p = plg.nieuwe(cfg.basis, str(data.get("id") or ""), str(data.get("naam") or ""), str(data.get("soort") or "uitbreiding"),
                           dev.get("naam", ""))
        except plg.PluginFout as e:
            raise HTTPException(400, str(e))
        return {"map": str(p)}

    @app.post("/api/plugins/ontwikkel/{pid}/publiceren")
    def ontwikkel_publiceren(pid: str, data: dict):
        _alleen_ontwikkelaar()
        try:
            r = plg.publiceer(cfg.basis, pid, data.get("stap") or None)
        except plg.PluginFout as e:
            raise HTTPException(400, str(e))
        basis_repo = plg.winkel_repo(cfg) or "https://github.com"
        import urllib.parse
        r["aanmelden"] = (basis_repo + "/issues/new?template=plugin.yml&title="
                          + urllib.parse.quote(f"Plugin: {r['entry']['naam']} {r['entry']['versie']}")
                          + "&entry=" + urllib.parse.quote(json.dumps(r["entry"], ensure_ascii=False, indent=2)))
        return r

    @app.post("/api/plugins/ontwikkel/{pid}/map")
    def ontwikkel_map(pid: str):
        _alleen_ontwikkelaar()
        p = plg._map_van(cfg.basis, pid) or plg.mappen(cfg.basis)["ontwikkel"]
        if sys.platform == "win32":
            os.startfile(str(p))  # noqa: S606
        return {"map": str(p)}

    @app.post("/api/plugins")
    def plugins_zet(data: dict):
        naam = str(data.get("naam") or "")
        if naam not in PLUGINS_SCHAKELBAAR:
            raise HTTPException(400, "Deze plugin kan niet uit.")
        c = con()
        try:
            uit = plugins_uit(c)
            (uit.discard if data.get("aan") else uit.add)(naam)
            c.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('plugins_uit', ?)", (json.dumps(sorted(uit)),))
            c.commit()
            return {"uit": sorted(uit)}
        finally:
            c.close()

    @app.get("/api/ping")
    def ping():
        return {"ok": True, "app": "studiehulp"}

    @app.get("/api/status")
    def status():
        c = con()
        wacht = c.execute("SELECT COUNT(*) FROM bronnen WHERE status IN ('wacht','bezig')").fetchone()[0]
        c.close()
        inbox = sum(1 for p in cfg.inbox.rglob("*") if p.is_file() and not p.name.endswith(".part"))
        return {**verwerker.status, "wachtrij": wacht, "inbox": inbox, "log": list(verwerker.log)[-80:],
                "taken": taken, "datamap": str(cfg.basis), "laatste_ophalen": staat["laatste_ophalen"], "plugin_verzoek": plugin_verzoek["id"],
                "activiteit": activiteit if taken.get("ophalen") == "bezig" else None, "uitgelogd": uitgelogd,
                "update_klaar": code_stempel()["tijd"] > start_stempel["tijd"] + 1}

    @app.post("/api/verwerk")
    def verwerk(ook_fouten: bool = False):
        if ook_fouten:
            c = con()
            c.execute("UPDATE bronnen SET status = 'wacht', fout = NULL WHERE status = 'fout'")
            c.commit(); c.close()
        verwerker.maak_wakker()
        return {"ok": True}

    @app.post("/api/afsluiten")
    def afsluiten():
        threading.Timer(0.4, SCHIL.stop).start()
        return {"ok": True}

    @app.post("/api/herstart")
    def herstart():
        """Na een update: zo nodig nieuwe onderdelen installeren en de app opnieuw starten."""
        def run():
            nu = code_stempel()
            if nu["afhankelijkheden"] != start_stempel["afhankelijkheden"]:
                verwerker.melding("Nieuwe onderdelen installeren…")
                ok, uitvoer = installeer_afhankelijkheden()
                if not ok:
                    verwerker.melding(f"Installeren mislukt; draai Bijwerken.bat. ({uitvoer[-300:]})")
                    taken["herstart"] = "fout"
                    return
            verwerker.melding("Collegio wordt opnieuw gestart…")
            start_nieuw_exemplaar()
            time.sleep(0.5)
            SCHIL.stop()
        achtergrond("herstart", run)
        return {"ok": True}

    @app.post("/api/venster")
    def venster():
        """Wordt aangeroepen als je Studiehulp opnieuw opent terwijl hij al draait."""
        open_venster()
        controleer_als_nodig(minuten=30)
        return {"ok": True}

    @app.post("/api/venster-dicht")
    def venster_dicht():
        if not SCHIL.uitleg_gegeven and SCHIL.icoon is not None:
            SCHIL.uitleg_gegeven = True
            SCHIL.melding("Collegio werkt op de achtergrond door. Helemaal stoppen: rechtsklik op het "
                          "pictogram rechtsonder en kies Afsluiten.")
        return {"ok": True}

    @app.post("/api/open-map")
    def open_map(welke: str = "basis", vak: str = ""):
        pad = {"basis": cfg.basis, "inbox": cfg.inbox, "samenvattingen": cfg.samenvattingen, "delen": cfg.basis / "Delen"}.get(welke, cfg.basis)
        pad.mkdir(parents=True, exist_ok=True)
        if vak:
            kandidaat = cfg.samenvattingen / materiaal._bestandsnaam(vak)
            pad = kandidaat if kandidaat.exists() else cfg.samenvattingen
        if sys.platform == "win32":
            os.startfile(pad)  # type: ignore[attr-defined]
        return {"pad": str(pad)}

    # ------------------------------------------------------------ vakken en bronnen
    @app.get("/api/vakken")
    def vakken():
        c = con()
        uit = []
        for v in c.execute("SELECT * FROM vakken ORDER BY naam"):
            weken: dict[int, list] = {}
            for b in c.execute("SELECT * FROM bronnen WHERE vak_id = ? ORDER BY week, code", (v["id"],)):
                weken.setdefault(b["week"], []).append({**{k: b[k] for k in
                    ("id", "code", "titel", "soort", "status", "fout", "duur", "week")},
                    "ander_vak": vermoedelijk_ander_vak(c, b["id"])})
            sv = [dict(r) for r in c.execute(
                """SELECT niveau, sleutel, MAX(versie) versie, MAX(aangemaakt) tijd FROM samenvattingen WHERE vak_id = ?
                   GROUP BY niveau, sleutel ORDER BY niveau, sleutel""", (v["id"],))]
            nv = c.execute("SELECT COUNT(*) FROM vragen WHERE vak_id = ?", (v["id"],)).fetchone()[0]
            toetsen = [dict(r) for r in c.execute(
                """SELECT t.id, t.code, t.titel, COUNT(p.id) paginas, COALESCE(SUM(LENGTH(p.tekst)), 0) tekens
                   FROM toetsen t LEFT JOIN toets_paginas p ON p.toets_id = t.id
                   WHERE t.vak_id = ? GROUP BY t.id ORDER BY t.id""", (v["id"],))]
            uit.append({"id": v["id"], "naam": v["naam"], "canvas_course_id": v["canvas_course_id"],
                        "panopto_url": v["panopto_url"], "week1_start": v["week1_start"],
                        "actief": bool(v["actief"]) if "actief" in v.keys() else True,
                        "weken": [{"week": w, "bronnen": bs} for w, bs in sorted(weken.items())],
                        "samenvattingen": sv, "vragen": nv, "toetsen": toetsen})
        c.close()
        return uit

    @app.post("/api/vakken")
    def nieuw_vak(data: dict):
        if not str(data.get("naam", "")).strip():
            raise HTTPException(400, "Geef het vak een naam.")
        c = con()
        try:
            v = db.maak_vak(c, str(data.get("naam", "")), STANDAARD_JARGON)
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()
        veilig.onder(cfg.inbox, v["naam"]).mkdir(parents=True, exist_ok=True)
        return {"id": v["id"], "naam": v["naam"]}

    @app.post("/api/upload")
    async def upload(vak: str = Form(...), week: str = Form("0"), bestanden: list[UploadFile] = File(...)):
        c = con()
        rij = c.execute("SELECT naam FROM vakken WHERE naam = ?", (vak.strip(),)).fetchone()   # alleen bestaande vakken
        c.close()
        if not rij:
            raise HTTPException(400, "Kies een bestaand vak.")
        vak = rij["naam"]
        is_toets = week == "toets"
        toegestaan_ext = TOETS_EXT if is_toets else AUDIO_EXT | SLIDE_EXT
        wk = 0 if is_toets or not week.isdigit() else int(week)
        try:
            doelmap = veilig.onder(cfg.inbox, vak, TOETS_MAP if is_toets else f"Week {wk}" if wk else "Week onbekend")
        except ValueError as e:
            raise HTTPException(400, str(e))
        doelmap.mkdir(parents=True, exist_ok=True)
        opgeslagen, geweigerd = [], []
        for f in bestanden:
            naam = Path((f.filename or "bestand").replace("\\", "/")).name
            if Path(naam).suffix.lower() not in toegestaan_ext or not veilig.binnen(doelmap, doelmap / naam) \
                    or naam.strip(". ") != naam.strip():
                geweigerd.append(naam)
                continue
            doel = doelmap / naam
            tijdelijk = doel.with_name(doel.name + ".part")
            with open(tijdelijk, "wb") as uit:
                while blok := await f.read(1 << 20):
                    uit.write(blok)
            tijdelijk.replace(doel)
            oud = time.time() - 60  # direct oppakbaar (de inbox wacht anders op 'nog aan het kopiëren')
            os.utime(doel, (oud, oud))
            opgeslagen.append(naam)
        verwerker.maak_wakker()
        return {"opgeslagen": opgeslagen, "geweigerd": geweigerd}

    def _bron(c, bron_id: int) -> sqlite3.Row:
        b = c.execute("SELECT * FROM bronnen WHERE id = ?", (bron_id,)).fetchone()
        if not b:
            raise HTTPException(404, "Bron niet gevonden")
        return b

    @app.get("/api/bron/{bron_id}/bestand")
    def bron_bestand(bron_id: int):
        c = con(); b = _bron(c, bron_id); c.close()
        if not Path(b["pad"]).exists():
            raise HTTPException(404, "Bestand niet meer aanwezig")
        return FileResponse(b["pad"])

    _png_cache: dict[tuple, bytes] = {}

    def _pdf_pagina_png(sleutel: tuple, pad: str, nr: int) -> Response:
        if sleutel not in _png_cache:
            if not pad.lower().endswith(".pdf"):
                raise HTTPException(404, "Alleen PDF's kunnen als afbeelding getoond worden")
            import pymupdf
            if not Path(pad).exists():
                raise HTTPException(404, "Het bestand is niet (meer) gevonden.")
            with pymupdf.open(pad) as doc:
                if not 1 <= nr <= doc.page_count:
                    raise HTTPException(404, "Slide bestaat niet")
                _png_cache[sleutel] = doc[nr - 1].get_pixmap(dpi=110).tobytes("png")
            if len(_png_cache) > 200:
                _png_cache.pop(next(iter(_png_cache)))
        return Response(_png_cache[sleutel], media_type="image/png")

    @app.get("/api/slide/{bron_id}/{nr}.png")
    def slide_png(bron_id: int, nr: int):
        c = con(); b = _bron(c, bron_id); c.close()
        return _pdf_pagina_png(("b", bron_id, nr), b["pad"], nr)

    @app.get("/api/toets/{toets_id}/{nr}.png")
    def toets_png(toets_id: int, nr: int):
        c = con(); t = c.execute("SELECT * FROM toetsen WHERE id = ?", (toets_id,)).fetchone(); c.close()
        if not t:
            raise HTTPException(404, "Oefentoets niet gevonden")
        return _pdf_pagina_png(("t", toets_id, nr), t["pad"], nr)

    @app.delete("/api/toets/{toets_id}")
    def toets_verwijder(toets_id: int):
        c = con()
        t = c.execute("SELECT * FROM toetsen WHERE id = ?", (toets_id,)).fetchone()
        if not t:
            raise HTTPException(404, "Oefentoets niet gevonden")
        ids = [r[0] for r in c.execute("SELECT id FROM toets_paginas WHERE toets_id = ?", (toets_id,))]
        for i in ids:
            c.execute("DELETE FROM zoekindex WHERE soort = 'toets' AND ref_id = ?", (i,))
        c.execute("DELETE FROM toets_paginas WHERE toets_id = ?", (toets_id,))
        c.execute("DELETE FROM toetsen WHERE id = ?", (toets_id,))
        c.commit(); c.close()
        pad = Path(t["pad"])
        if pad.exists():
            doel = cfg.bestanden / "_verwijderd" / pad.name
            doel.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(pad), doel if not doel.exists() else doel.with_name(f"{time.time():.0f}-{pad.name}"))
        return {"ok": True}

    @app.post("/api/bron/{bron_id}/opnieuw")
    def bron_opnieuw(bron_id: int):
        c = con()
        c.execute("UPDATE bronnen SET status = 'wacht', fout = NULL WHERE id = ?", (bron_id,))
        c.commit(); c.close()
        verwerker.maak_wakker()
        return {"ok": True}

    @app.post("/api/bron/{bron_id}/week")
    def bron_week(bron_id: int, data: dict):
        return bron_verplaats(bron_id, {"week": data.get("week", 0)})

    @app.post("/api/bron/{bron_id}/verplaats")
    def bron_verplaats(bron_id: int, data: dict):
        from .pipeline import verplaats_bron
        c = con()
        try:
            b = _bron(c, bron_id)
            try:
                week = int(data["week"]) if str(data.get("week", "")).strip() != "" else b["week"]
            except ValueError:
                raise HTTPException(400, "Kies een geldige week.")
            return {"code": verplaats_bron(cfg, c, bron_id, data.get("vak") or None, week)}
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    @app.delete("/api/bron/{bron_id}")
    def bron_verwijder(bron_id: int):
        c = con()
        b = _bron(c, bron_id)
        db.wis_inhoud_bron(c, bron_id)
        c.execute("DELETE FROM bronnen WHERE id = ?", (bron_id,))
        c.commit(); c.close()
        pad = Path(b["pad"])
        if pad.exists():  # niet echt weggooien: naar _verwijderd, dan kun je het terughalen
            doel = cfg.bestanden / "_verwijderd" / pad.name
            doel.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(pad), doel if not doel.exists() else doel.with_name(f"{time.time():.0f}-{pad.name}"))
        return {"ok": True}

    # ------------------------------------------------------------ verwijzingen, samenvattingen, zoeken
    @app.get("/api/verwijzing")
    def verwijzing(vak: str, ref: str):
        c = con()
        try:
            v = db.vak_of_fout(c, vak)
            code, tijd, nr = db.parse_verwijzing(ref)
            if code.startswith("T"):
                t = c.execute("SELECT * FROM toetsen WHERE vak_id = ? AND code = ?", (v["id"], code)).fetchone()
                if not t:
                    raise HTTPException(404, f"Oefentoets {code} bestaat niet")
                return {"code": code, "titel": t["titel"], "soort": "toets", "toets_id": t["id"], "slide": nr,
                        "png": t["pad"].lower().endswith(".pdf") and nr is not None,
                        "html": render(materiaal.toon_bron(c, v["naam"], ref))}
            b = c.execute("SELECT * FROM bronnen WHERE vak_id = ? AND code = ?", (v["id"], code)).fetchone()
            if not b:
                raise HTTPException(404, f"Bron {code} bestaat niet")
            tekst = materiaal.toon_bron(c, v["naam"], ref)
            ext = Path(b["pad"]).suffix.lower()
            return {"code": code, "titel": b["titel"], "soort": b["soort"], "bron_id": b["id"], "tijd": tijd,
                    "slide": nr, "video": ext in {".mp4", ".mkv", ".webm", ".mov"},
                    "png": b["soort"] == "slides" and ext == ".pdf" and nr is not None,
                    "html": render(tekst)}
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    # ------------------------------------------------------------ lezer
    ECLI_RE = re.compile(r"(?<![\w/=:])(ECLI:NL:[A-Z]{2,6}:\d{4}:[A-Z0-9]{2,10})")

    def juridisch() -> bool:
        c = con()
        try:
            return plg.pakket_actief(c, cfg.basis)
        finally:
            c.close()

    def render_lezer(tekst: str, ecli: bool = False) -> str:
        h = render(tekst)
        if not ecli:
            return h
        # ECLI's klikbaar maken (officiële deeplink van rechtspraak.nl), niet binnen bestaande tags/links
        delen = re.split(r"(<[^>]+>)", h)
        in_link = False
        for i, d in enumerate(delen):
            if d.startswith("<a"):
                in_link = True
            elif d.startswith("</a"):
                in_link = False
            elif not d.startswith("<") and not in_link:
                delen[i] = ECLI_RE.sub(lambda m: f'<a class="ecli" href="http://deeplink.rechtspraak.nl/uitspraak?id={m.group(1)}" '
                                                 f'target="_blank" rel="noopener">{m.group(1)}</a>', d)
        return "".join(delen)

    def _sv_sleutel(niveau: str, sleutel: str) -> str:
        if niveau == "totaal":
            return "totaal"
        if niveau == "week":
            return str(int(re.sub(r"\D", "", sleutel) or 0))
        return sleutel

    @app.get("/lezer", response_class=HTMLResponse)
    def lezer():
        return (STATIC / "lezer.html").read_text(encoding="utf-8")

    @app.get("/api/lezer/samenvatting")
    def lezer_samenvatting(vak: str, niveau: str, sleutel: str = "", versie: int = 0, vergelijk: int = 0):
        c = con()
        try:
            v = db.vak_of_fout(c, vak)
            sl = _sv_sleutel(niveau, sleutel)
            versies = [dict(r) for r in c.execute(
                "SELECT versie, aangemaakt FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=? ORDER BY versie",
                (v["id"], niveau, sl))]
            if not versies:
                raise HTTPException(404, "Deze samenvatting bestaat (nog) niet.")
            versie = versie or versies[-1]["versie"]
            r = c.execute("SELECT * FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=? AND versie=?",
                          (v["id"], niveau, sl, versie)).fetchone()
            if not r:
                raise HTTPException(404, "Deze versie bestaat niet.")
            tekst = r["inhoud"]
            jur = plg.pakket_actief(c, cfg.basis)
            verwijderd: list[str] = []
            if vergelijk:
                oud = c.execute("SELECT inhoud FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=? AND versie=?",
                                (v["id"], niveau, sl, vergelijk)).fetchone()
                oude_blokken = {b.strip() for b in re.split(r"\n\s*\n", oud["inhoud"]) if b.strip()} if oud else set()
                nieuwe_blokken = [b for b in re.split(r"\n\s*\n", tekst) if b.strip()]
                html_delen = []
                for b in nieuwe_blokken:
                    klasse = "" if b.strip() in oude_blokken else " diff-nieuw"
                    html_delen.append(f'<div class="blok{klasse}">{render_lezer(b, jur)}</div>')
                verwijderd = [render_lezer(b, jur) for b in oude_blokken - {b.strip() for b in nieuwe_blokken}]
                html_inhoud = "".join(html_delen)
            else:
                html_inhoud = render_lezer(tekst, jur)
            titel = {"week": f"Week {sl}", "totaal": "Totaalsamenvatting"}.get(niveau, sl)
            return {"vak": v["naam"], "niveau": niveau, "sleutel": sl, "titel": titel, "versie": versie,
                    "versies": versies, "aangemaakt": r["aangemaakt"], "html": html_inhoud,
                    "verwijderd": verwijderd, "woorden": len(re.findall(r"\w+", tekst)),
                    "markeringen": plg.markering_namen(c, cfg.basis), "rechten": jur}
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    def _ann(r) -> dict:
        return {k: r[k] for k in ("id", "kleur", "citaat", "voor", "na", "positie", "opmerking", "versie",
                                  "aangemaakt", "gewijzigd")}

    @app.get("/api/annotaties")
    def annotaties(vak: str, niveau: str, sleutel: str = ""):
        c = con()
        try:
            v = db.vak_of_fout(c, vak)
            return [_ann(r) for r in c.execute(
                "SELECT * FROM annotaties WHERE vak_id=? AND niveau=? AND sleutel=? ORDER BY positie",
                (v["id"], niveau, _sv_sleutel(niveau, sleutel)))]
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    @app.post("/api/annotaties")
    def annotatie_nieuw(data: dict):
        c = con()
        try:
            v = db.vak_of_fout(c, str(data["vak"]))
            kleur = data.get("kleur", "geel")
            if kleur not in materiaal.KLEUR_BETEKENIS:
                raise HTTPException(400, "Onbekende kleur")
            citaat = str(data.get("citaat", "")).strip()
            if not citaat:
                raise HTTPException(400, "Geen tekst geselecteerd")
            cur = c.execute(
                """INSERT INTO annotaties (vak_id, niveau, sleutel, versie, kleur, citaat, voor, na, positie, opmerking,
                   aangemaakt, gewijzigd) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (v["id"], data["niveau"], _sv_sleutel(data["niveau"], str(data.get("sleutel", ""))), int(data.get("versie", 1)),
                 kleur, citaat[:5000], str(data.get("voor", ""))[-80:], str(data.get("na", ""))[:80],
                 int(data.get("positie", 0)), str(data.get("opmerking", "")), db.nu(), db.nu()))
            c.commit()
            return _ann(c.execute("SELECT * FROM annotaties WHERE id = ?", (cur.lastrowid,)).fetchone())
        finally:
            c.close()

    @app.patch("/api/annotaties/{ann_id}")
    def annotatie_wijzig(ann_id: int, data: dict):
        c = con()
        try:
            if "kleur" in data and data["kleur"] not in materiaal.KLEUR_BETEKENIS:
                raise HTTPException(400, "Onbekende kleur")
            for veld in ("kleur", "opmerking"):
                if veld in data:
                    c.execute(f"UPDATE annotaties SET {veld} = ?, gewijzigd = ? WHERE id = ?", (str(data[veld]), db.nu(), ann_id))
            c.commit()
            r = c.execute("SELECT * FROM annotaties WHERE id = ?", (ann_id,)).fetchone()
            if not r:
                raise HTTPException(404, "Markering niet gevonden")
            return _ann(r)
        finally:
            c.close()

    @app.delete("/api/annotaties/{ann_id}")
    def annotatie_weg(ann_id: int):
        c = con()
        c.execute("DELETE FROM annotaties WHERE id = ?", (ann_id,))
        c.commit(); c.close()
        return {"ok": True}

    @app.get("/api/annotaties/export")
    def annotaties_export(vak: str, niveau: str, sleutel: str = ""):
        c = con()
        try:
            v = db.vak_of_fout(c, vak)
            sl = _sv_sleutel(niveau, sleutel)
            rijen = c.execute("SELECT * FROM annotaties WHERE vak_id=? AND niveau=? AND sleutel=? ORDER BY positie",
                              (v["id"], niveau, sl)).fetchall()
            namen = {**materiaal.KLEUR_BETEKENIS, **plg.markering_namen(c, cfg.basis)}
        finally:
            c.close()
        titel = {"week": f"week {sl}", "totaal": "totaalsamenvatting"}.get(niveau, sl)
        regels = [f"# Markeringen – {v['naam']}, {titel}", ""]
        for soort, label in namen.items():
            groep = [r for r in rijen if r["kleur"] == soort]
            if not groep:
                continue
            regels += [f"## {label}", ""]
            for r in groep:
                regels.append(f"> {r['citaat']}")
                if r["opmerking"]:
                    regels.append(f"\n{r['opmerking']}")
                regels.append("")
        naam = re.sub(r"[^\w -]", "", f"Markeringen {v['naam']} {titel}").strip() + ".md"
        from urllib.parse import quote
        return Response("\n".join(regels), media_type="text/markdown; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(naam)}"})

    # ------------------------------------------------------------ transcriptviewer
    @app.get("/transcript", response_class=HTMLResponse)
    def transcript_pagina():
        return (STATIC / "transcript.html").read_text(encoding="utf-8")

    @app.get("/api/transcript/{bron_id}")
    def transcript(bron_id: int):
        c = con()
        try:
            b = _bron(c, bron_id)
            if b["soort"] != "audio":
                raise HTTPException(400, "Dit is geen opname.")
            v = c.execute("SELECT naam FROM vakken WHERE id = ?", (b["vak_id"],)).fetchone()
            rijen = c.execute(
                """SELECT g.id, g.start, g.eind, g.tekst, s.id slide_id, s.nr, s.tekst slide_tekst, sb.code slide_code,
                          sb.id slide_bron, k.score, sb.pad slide_pad
                   FROM segmenten g LEFT JOIN koppelingen k ON k.segment_id = g.id
                   LEFT JOIN slides s ON s.id = k.slide_id LEFT JOIN bronnen sb ON sb.id = s.bron_id
                   WHERE g.bron_id = ? ORDER BY g.start""", (bron_id,)).fetchall()
            ankers = {r[0] for r in c.execute(
                "SELECT k.segment_id FROM slide_ankers k JOIN segmenten g ON g.id = k.segment_id WHERE g.bron_id = ?", (bron_id,))}
            seg = []
            for r in rijen:
                slide = None
                if r["slide_id"]:
                    kop = slide_kop(r["slide_tekst"], r["nr"])
                    slide = {"id": r["slide_id"], "code": r["slide_code"], "nr": r["nr"], "kop": kop[:120],
                             "bron": r["slide_bron"], "pdf": (r["slide_pad"] or "").lower().endswith(".pdf"),
                             "onzeker": (r["score"] or 0) < materiaal.ONZEKER}
                seg.append({"id": r["id"], "start": r["start"], "eind": r["eind"], "tekst": r["tekst"], "slide": slide,
                            "anker": r["id"] in ankers})
            return {"id": b["id"], "code": b["code"], "titel": b["titel"], "vak": v["naam"], "week": b["week"],
                    "duur": b["duur"], "status": b["status"],
                    "video": Path(b["pad"]).suffix.lower() in {".mp4", ".mkv", ".webm", ".mov"}, "segmenten": seg}
        finally:
            c.close()

    @app.get("/api/transcript/{bron_id}/slides")
    def transcript_slides(bron_id: int):
        """Alle slides van de week van deze opname, voor de 'slide klopt niet'-kiezer."""
        c = con()
        try:
            b = _bron(c, bron_id)
            uit = []
            for d in c.execute("SELECT id, code, titel, pad FROM bronnen WHERE vak_id = ? AND week = ? AND soort = 'slides' "
                               "AND status = 'klaar' ORDER BY code", (b["vak_id"], b["week"])):
                slides = []
                for s in c.execute("SELECT id, nr, tekst FROM slides WHERE bron_id = ? ORDER BY nr", (d["id"],)):
                    kop = slide_kop(s["tekst"], s["nr"])
                    slides.append({"id": s["id"], "nr": s["nr"], "kop": kop[:100]})
                if slides:
                    uit.append({"bron": d["id"], "code": d["code"], "titel": d["titel"],
                                "pdf": (d["pad"] or "").lower().endswith(".pdf"),
                                "college": not pipeline.NIET_COLLEGE.search(f"{d['titel']} {Path(d['pad'] or '').name}"),
                                "slides": slides})
            return {"decks": uit}
        finally:
            c.close()

    def _herkoppel_opname(c, seg_id: int) -> int:
        r = c.execute("SELECT b.id, b.vak_id, b.week FROM segmenten g JOIN bronnen b ON b.id = g.bron_id WHERE g.id = ?",
                      (seg_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Zin niet gevonden")
        pipeline.koppel_week(cfg, c, r["vak_id"], r["week"])
        return r["id"]

    @app.post("/api/segment/{seg_id}/slide")
    def zet_slide(seg_id: int, data: dict):
        """Handmatig anker: vanaf deze zin hoort deze slide. Daarna wordt de hele opname opnieuw gekoppeld."""
        slide_id = int(data.get("slide_id") or 0)
        c = con()
        try:
            if not c.execute("SELECT 1 FROM slides WHERE id = ?", (slide_id,)).fetchone():
                raise HTTPException(404, "Slide niet gevonden")
            c.execute("INSERT OR REPLACE INTO slide_ankers (segment_id, slide_id, gemaakt) VALUES (?,?,?)",
                      (seg_id, slide_id, db.nu()))
            bron_id = _herkoppel_opname(c, seg_id)
            c.commit()
            return transcript(bron_id)
        finally:
            c.close()

    @app.delete("/api/segment/{seg_id}/slide")
    def wis_anker(seg_id: int):
        c = con()
        try:
            c.execute("DELETE FROM slide_ankers WHERE segment_id = ?", (seg_id,))
            bron_id = _herkoppel_opname(c, seg_id)
            c.commit()
            return transcript(bron_id)
        finally:
            c.close()

    @app.delete("/api/transcript/{bron_id}/ankers")
    def wis_ankers(bron_id: int):
        c = con()
        try:
            b = _bron(c, bron_id)
            c.execute("DELETE FROM slide_ankers WHERE segment_id IN (SELECT id FROM segmenten WHERE bron_id = ?)", (bron_id,))
            pipeline.koppel_week(cfg, c, b["vak_id"], b["week"])
            c.commit()
            return transcript(bron_id)
        finally:
            c.close()

    def _segment_bijwerken(c, seg_id: int, tekst: str) -> None:
        r = c.execute("SELECT g.id, b.vak_id FROM segmenten g JOIN bronnen b ON b.id = g.bron_id WHERE g.id = ?",
                      (seg_id,)).fetchone()
        if not r:
            raise HTTPException(404, "Zin niet gevonden")
        c.execute("UPDATE segmenten SET tekst = ? WHERE id = ?", (tekst, seg_id))
        c.execute("DELETE FROM zoekindex WHERE soort = 'segment' AND ref_id = ?", (seg_id,))
        db.indexeer(c, tekst, "segment", seg_id, r["vak_id"])

    @app.patch("/api/segment/{seg_id}")
    def segment_wijzig(seg_id: int, data: dict):
        tekst = re.sub(r"\s+", " ", str(data.get("tekst", ""))).strip()
        if not tekst:
            raise HTTPException(400, "Een zin kan niet leeg zijn.")
        c = con()
        try:
            _segment_bijwerken(c, seg_id, tekst)
            c.commit()
            return {"id": seg_id, "tekst": tekst}
        finally:
            c.close()

    @app.post("/api/transcript/{bron_id}/vervang")
    def transcript_vervang(bron_id: int, data: dict):
        """Zoek-en-vervang in één transcript (bijv. een steeds verkeerd verstane naam). Hele woorden, hoofdletterongevoelig."""
        zoek, vervang = str(data.get("zoek", "")).strip(), str(data.get("vervang", "")).strip()
        if not zoek:
            raise HTTPException(400, "Vul in wat er vervangen moet worden.")
        patroon = re.compile(r"(?<!\w)" + re.escape(zoek) + r"(?!\w)", re.IGNORECASE)
        c = con()
        try:
            _bron(c, bron_id)
            gewijzigd = []
            for r in c.execute("SELECT id, tekst FROM segmenten WHERE bron_id = ?", (bron_id,)).fetchall():
                nieuw, n = patroon.subn(vervang, r["tekst"])
                if n:
                    _segment_bijwerken(c, r["id"], nieuw)
                    gewijzigd.append({"id": r["id"], "tekst": nieuw})
            if data.get("als_jargon") and vervang:
                b = _bron(c, bron_id)
                v = c.execute("SELECT naam FROM vakken WHERE id = ?", (b["vak_id"],)).fetchone()
                materiaal.voeg_jargon_toe(c, v["naam"], [vervang])
            c.commit()
            return {"aantal": len(gewijzigd), "segmenten": gewijzigd}
        finally:
            c.close()

    @app.get("/api/transcript/{bron_id}/tekst")
    def transcript_tekst(bron_id: int, tijden: bool = True):
        from urllib.parse import quote
        c = con()
        try:
            b = _bron(c, bron_id)
            regels = [f"{b['titel']} ({b['code']})", ""]
            vorige_slide = None
            for r in c.execute("""SELECT g.start, g.tekst, k.slide_id, s.nr, sb.code FROM segmenten g
                                  LEFT JOIN koppelingen k ON k.segment_id = g.id LEFT JOIN slides s ON s.id = k.slide_id
                                  LEFT JOIN bronnen sb ON sb.id = s.bron_id WHERE g.bron_id = ? ORDER BY g.start""", (bron_id,)):
                if r["slide_id"] and r["slide_id"] != vorige_slide:
                    regels += ["", f"--- Slide {r['code']} p{r['nr']} ---"]
                    vorige_slide = r["slide_id"]
                regels.append(f"[{db.fmt_tijd(r['start'])}] {r['tekst']}" if tijden else r["tekst"])
        finally:
            c.close()
        naam = Path(b["titel"]).stem + " - transcript.txt"
        return Response("\n".join(regels), media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(naam)}"})

    # ------------------------------------------------------------ samenvatting bewerken
    @app.post("/api/lezer/voorbeeld")
    def lezer_voorbeeld(data: dict):
        return {"html": render_lezer(str(data.get("tekst", "")), juridisch())}

    @app.get("/api/lezer/bron")
    def lezer_brontekst(vak: str, niveau: str, sleutel: str = "", versie: int = 0):
        c = con()
        try:
            v = db.vak_of_fout(c, vak)
            sl = _sv_sleutel(niveau, sleutel)
            q = "SELECT inhoud, versie FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=?"
            r = c.execute(q + (" AND versie=?" if versie else " ORDER BY versie DESC LIMIT 1"),
                          (v["id"], niveau, sl, versie) if versie else (v["id"], niveau, sl)).fetchone()
            if not r:
                raise HTTPException(404, "Samenvatting niet gevonden")
            return {"inhoud": r["inhoud"], "versie": r["versie"],
                    "bronnen": [{"code": b["code"], "titel": b["titel"], "soort": b["soort"]} for b in c.execute(
                        "SELECT code, titel, soort FROM bronnen WHERE vak_id = ? ORDER BY week, code", (v["id"],))]}
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    @app.post("/api/lezer/opslaan")
    def lezer_opslaan(data: dict):
        inhoud = str(data.get("inhoud", ""))
        if len(inhoud.strip()) < 10:
            raise HTTPException(400, "De samenvatting is (bijna) leeg; niet opgeslagen.")
        c = con()
        try:
            rapport = materiaal.sla_samenvatting_op(c, cfg, str(data["vak"]), str(data["niveau"]), str(data.get("sleutel", "")), inhoud)
            v = db.vak_of_fout(c, str(data["vak"]))
            sl = _sv_sleutel(str(data["niveau"]), str(data.get("sleutel", "")))
            versie = c.execute("SELECT MAX(versie) FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=?",
                               (v["id"], data["niveau"], sl)).fetchone()[0]
            return {"rapport": rapport, "versie": versie}
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    # ------------------------------------------------------------ schrijfstijl
    @app.get("/api/schrijfstijl")
    def get_schrijfstijl(vak: str = ""):
        c = con()
        try:
            stijl, herkomst = materiaal.lees_stijl(c, vak or None)
            return {"instellingen": stijl, "herkomst": herkomst, "instructies": materiaal.stijl_instructies(stijl)}
        finally:
            c.close()

    @app.post("/api/schrijfstijl")
    def set_schrijfstijl(data: dict):
        c = con()
        try:
            materiaal.bewaar_stijl(c, data.get("vak") or None, data.get("instellingen"))
            stijl, herkomst = materiaal.lees_stijl(c, data.get("vak") or None)
            return {"instellingen": stijl, "herkomst": herkomst, "instructies": materiaal.stijl_instructies(stijl)}
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    @app.get("/api/recent-bronnen")
    def recent_bronnen():
        c = con()
        rijen = c.execute(
            """SELECT b.id, b.code, b.titel, b.soort, b.status, b.week, b.toegevoegd, b.duur, v.naam vak
               FROM bronnen b JOIN vakken v ON v.id = b.vak_id ORDER BY b.toegevoegd DESC, b.id DESC LIMIT 6""").fetchall()
        uit = [{**dict(r), "ander_vak": vermoedelijk_ander_vak(c, r["id"])} for r in rijen]
        c.close()
        return uit

    @app.post("/api/bron/{bron_id}/toon")
    def bron_toon(bron_id: int):
        c = con(); b = _bron(c, bron_id); c.close()
        if sys.platform == "win32" and Path(b["pad"]).exists():
            subprocess.Popen(["explorer", "/select,", b["pad"]])
        return {"pad": b["pad"]}

    def _maak_deelversie(data: dict) -> tuple[Path, str]:
        from . import delen
        formaat = "html" if data.get("formaat") == "html" else "pdf"
        c = con()
        try:
            naam, titel, body = delen.bouw(c, str(data.get("vak") or ""), str(data.get("niveau") or ""), str(data.get("sleutel") or ""),
                                           int(data.get("versie") or 0), "weg" if data.get("bronnen") == "weg" else "leesbaar")
        finally:
            c.close()
        doelmap = cfg.basis / "Delen"
        doelmap.mkdir(parents=True, exist_ok=True)
        pad = doelmap / f"{naam}.{formaat}"
        if formaat == "pdf":
            pad.write_bytes(delen.als_pdf(titel, body))
        else:
            pad.write_text(delen.als_html(titel, body), encoding="utf-8")
        return pad, formaat

    @app.post("/api/delen")
    def deelversie(data: dict):
        """Maakt een deelversie (zonder markeringen, notities en transcripten) en toont hem in de Verkenner."""
        pad, _ = _maak_deelversie(data)
        if sys.platform == "win32":
            subprocess.Popen(["explorer", "/select,", str(pad)])
        return {"pad": str(pad), "naam": pad.name, "map": str(pad.parent)}

    @app.get("/api/delen")
    def deelversie_download(vak: str, niveau: str, sleutel: str = "", versie: int = 0, formaat: str = "pdf", bronnen: str = "leesbaar"):
        pad, formaat = _maak_deelversie({"vak": vak, "niveau": niveau, "sleutel": sleutel, "versie": versie, "formaat": formaat, "bronnen": bronnen})
        return Response(pad.read_bytes(), media_type="application/pdf" if formaat == "pdf" else "text/html; charset=utf-8",
                        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(pad.name)}"})

    @app.get("/api/recent")
    def recent():
        c = con()
        rijen = c.execute(
            """SELECT v.naam vak, s.niveau, s.sleutel, MAX(s.versie) versie, MAX(s.aangemaakt) tijd
               FROM samenvattingen s JOIN vakken v ON v.id = s.vak_id
               GROUP BY s.vak_id, s.niveau, s.sleutel ORDER BY tijd DESC LIMIT 6""").fetchall()
        c.close()
        return [dict(r) for r in rijen]

    @app.get("/api/samenvatting")
    def samenvatting(vak: str, niveau: str, sleutel: str = "", ruw: bool = False):
        c = con()
        try:
            tekst = materiaal.lees_samenvatting(c, vak, niveau, sleutel or None)
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()
        return {"tekst": tekst} if ruw else {"html": render(tekst)}

    def _sv_bestand(vak_rij, niveau: str, sl: str) -> Path:
        naam = f"Week {int(sl):02d}" if niveau == "week" else f"Onderwerp - {sl}" if niveau == "onderwerp" else "Totaal"
        return cfg.samenvattingen / materiaal._bestandsnaam(vak_rij["naam"]) / f"{materiaal._bestandsnaam(naam)}.md"

    @app.delete("/api/samenvatting")
    def samenvatting_verwijder(vak: str, niveau: str, sleutel: str = "", versie: int = 0):
        """Verwijdert een hele samenvatting (alle versies) of één versie. Geeft de rijen terug zodat 'ongedaan maken' kan."""
        c = con()
        try:
            v = db.vak_of_fout(c, vak)
            sl = _sv_sleutel(niveau, sleutel)
            waar, args = "vak_id=? AND niveau=? AND sleutel=?", [v["id"], niveau, sl]
            if versie:
                waar += " AND versie=?"; args.append(versie)
            rijen = [dict(r) for r in c.execute(f"SELECT * FROM samenvattingen WHERE {waar}", args)]
            if not rijen:
                raise HTTPException(404, "Deze samenvatting bestaat niet (meer).")
            c.execute(f"DELETE FROM samenvattingen WHERE {waar}", args)
            c.commit()
            over = c.execute("SELECT COUNT(*) FROM samenvattingen WHERE vak_id=? AND niveau=? AND sleutel=?",
                             (v["id"], niveau, sl)).fetchone()[0]
            pad = _sv_bestand(v, niveau, sl)
            if over:
                materiaal.exporteer_samenvatting(c, cfg, v, niveau, sl)   # bestand = nieuwste overgebleven versie
            elif pad.exists():   # bestand niet weggooien maar opzij zetten
                doel = pad.parent / "_verwijderd" / pad.name
                doel.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(pad), doel if not doel.exists() else doel.with_name(f"{time.time():.0f}-{pad.name}"))
            return {"rijen": rijen, "over": over}
        finally:
            c.close()

    @app.post("/api/samenvatting/herstel")
    def samenvatting_herstel(data: dict):
        c = con()
        try:
            rijen = data.get("rijen") or []
            for r in rijen:
                c.execute("""INSERT OR IGNORE INTO samenvattingen (vak_id, niveau, sleutel, versie, inhoud, aangemaakt)
                             VALUES (?,?,?,?,?,?)""",
                          (int(r["vak_id"]), r["niveau"], str(r["sleutel"]), int(r["versie"]), r["inhoud"], r["aangemaakt"]))
            c.commit()
            for vak_id, niveau, sl in {(int(r["vak_id"]), r["niveau"], str(r["sleutel"])) for r in rijen}:
                v = c.execute("SELECT * FROM vakken WHERE id = ?", (vak_id,)).fetchone()
                if v:
                    materiaal.exporteer_samenvatting(c, cfg, v, niveau, sl)
            return {"ok": True}
        finally:
            c.close()

    @app.get("/api/zoek")
    def zoek(vak: str, q: str):
        c = con()
        try:
            return {"html": render(materiaal.zoek(c, vak, q, 30))}
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    @app.get("/api/zoek/lijst")
    def zoek_lijst(q: str, vak: str = "", max: int = 40):
        """Zoekresultaten als lijst (voor het zoekvenster), in één of alle vakken."""
        c = con()
        try:
            vak_ids = [db.vak_of_fout(c, vak)["id"]] if vak else [r[0] for r in c.execute("SELECT id FROM vakken")]
            uit = []
            for op in ("AND", "OR"):
                fq = materiaal._fts_query(q, op)
                if not fq or not vak_ids:
                    return []
                rijen = c.execute(
                    f"""SELECT soort, ref_id, vak_id, snippet(zoekindex, 0, '\x02', '\x03', '…', 18) AS fragment
                        FROM zoekindex WHERE zoekindex MATCH ? AND vak_id IN ({",".join("?" * len(vak_ids))})
                        ORDER BY bm25(zoekindex) LIMIT ?""", (fq, *vak_ids, max)).fetchall()
                if rijen:
                    break
            namen = {r[0]: r[1] for r in c.execute("SELECT id, naam FROM vakken")}
            for r in rijen:
                if r["soort"] == "segment":
                    x = c.execute("SELECT b.id bron, b.code, b.titel, b.week, g.start FROM segmenten g JOIN bronnen b ON b.id = g.bron_id WHERE g.id = ?", (r["ref_id"],)).fetchone()
                    if not x:
                        continue
                    ref, extra = f"{x['code']} {db.fmt_tijd(x['start'])}", {"bron": x["bron"], "tijd": x["start"]}
                elif r["soort"] == "toets":
                    x = c.execute("SELECT t.code, t.titel, p.nr, NULL week FROM toets_paginas p JOIN toetsen t ON t.id = p.toets_id WHERE p.id = ?", (r["ref_id"],)).fetchone()
                    if not x:
                        continue
                    ref, extra = f"{x['code']} p{x['nr']}", {}
                else:
                    x = c.execute("SELECT b.code, b.titel, b.week, s.nr FROM slides s JOIN bronnen b ON b.id = s.bron_id WHERE s.id = ?", (r["ref_id"],)).fetchone()
                    if not x:
                        continue
                    ref, extra = f"{x['code']} p{x['nr']}", {}
                frag = html_escape(r["fragment"]).replace("\x02", "<mark>").replace("\x03", "</mark>")
                uit.append({"vak": namen.get(r["vak_id"], ""), "soort": {"segment": "college", "slide": "slide", "toets": "toets"}.get(r["soort"], r["soort"]),
                            "ref": ref, "titel": x["titel"], "week": x["week"], "fragment": frag, **extra})
            return uit
        finally:
            c.close()

    @app.delete("/api/vakken/{vak_id}")
    def vak_verwijder(vak_id: int, naam: str = ""):
        """Verwijdert een vak met alles erin. Bestanden gaan naar _verwijderd (niet echt weg). Vraagt de naam ter bevestiging."""
        c = con()
        try:
            v = c.execute("SELECT * FROM vakken WHERE id = ?", (vak_id,)).fetchone()
            if not v:
                raise HTTPException(404, "Vak niet gevonden")
            if naam.strip() != v["naam"]:
                raise HTTPException(400, "Typ de naam van het vak precies over om te bevestigen.")
            if taken.get("ophalen") == "bezig":
                raise HTTPException(409, "Er wordt nu opgehaald. Probeer het zo nog eens.")
            paden = [r[0] for r in c.execute("SELECT pad FROM bronnen WHERE vak_id = ?", (vak_id,))]
            paden += [r[0] for r in c.execute("SELECT pad FROM toetsen WHERE vak_id = ?", (vak_id,))]
            for (bid,) in c.execute("SELECT id FROM bronnen WHERE vak_id = ?", (vak_id,)).fetchall():
                db.wis_inhoud_bron(c, bid)
            for (pid,) in c.execute("SELECT p.id FROM toets_paginas p JOIN toetsen t ON t.id = p.toets_id WHERE t.vak_id = ?", (vak_id,)).fetchall():
                c.execute("DELETE FROM zoekindex WHERE soort = 'toets' AND ref_id = ?", (pid,))
            c.execute("DELETE FROM zoekindex WHERE vak_id = ?", (vak_id,))
            c.execute("DELETE FROM vakken WHERE id = ?", (vak_id,))
            c.commit()
        finally:
            c.close()
        for p in paden:
            pad = Path(p or "")
            if p and pad.exists():
                doel = cfg.bestanden / "_verwijderd" / pad.name
                doel.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(pad), doel if not doel.exists() else doel.with_name(f"{time.time():.0f}-{pad.name}"))
        return {"ok": True}

    # ------------------------------------------------------------ oefenen in de app
    from . import oefenen

    @app.get("/oefenen", response_class=HTMLResponse)
    def oefenpagina():
        return (STATIC / "oefenen.html").read_text(encoding="utf-8")

    @app.get("/api/oefen/overzicht")
    def oefen_overzicht():
        c = con()
        try:
            return oefenen.overzicht(c)
        finally:
            c.close()

    def _bereik(data: dict) -> dict:
        b = data.get("bereik") or {}
        return {"vakken": [str(v) for v in b.get("vakken") or []],
                "weken": [int(w) for w in b.get("weken") or [] if str(w).lstrip("-").isdigit()],
                "onderwerp": str(b.get("onderwerp") or "")}

    @app.post("/api/oefen/sessie")
    def oefen_sessie(data: dict):
        modus = str(data.get("modus", "quiz"))
        if modus not in ("quiz", "kaarten", "fouten", "toets", "snel"):
            raise HTTPException(400, "Onbekende oefenvorm.")
        c = con()
        try:
            return oefenen.sessie(c, modus, _bereik(data), max(1, min(200, int(data.get("aantal") or 20))))
        finally:
            c.close()

    @app.post("/api/oefen/begeleid")
    def oefen_begeleid(data: dict):
        c = con()
        try:
            return oefenen.begeleid(c, _bereik(data))
        finally:
            c.close()

    @app.post("/api/oefen/antwoord")
    def oefen_antwoord(data: dict):
        c = con()
        try:
            return oefenen.antwoord(c, int(data["id"]), float(data.get("score", 0)), str(data.get("modus", "quiz")),
                                    int(data.get("combo") or 0))
        finally:
            c.close()

    @app.post("/api/oefen/einde")
    def oefen_einde(data: dict):
        c = con()
        try:
            return oefenen.einde(c, str(data.get("modus", "quiz")), _bereik(data), float(data.get("goed", 0)),
                                 int(data.get("totaal", 0)), int(data.get("seconden", 0)), int(data.get("punten", 0)),
                                 data.get("knoop") or None)
        finally:
            c.close()

    from . import oefenstukken

    @app.post("/api/oefen/stukken")
    def oefen_stukken(data: dict):
        c = con()
        try:
            return {"stukken": oefenstukken.lijst(c, _bereik(data)), "arresten": oefenstukken.arresten_overzicht(c)}
        finally:
            c.close()

    @app.get("/api/oefen/stuk/{stuk_id}")
    def oefen_stuk(stuk_id: int):
        c = con()
        try:
            return oefenstukken.haal(c, stuk_id)
        finally:
            c.close()

    @app.delete("/api/oefen/stuk/{stuk_id}")
    def oefen_stuk_weg(stuk_id: int):
        c = con()
        try:
            oefenstukken.verwijder(c, stuk_id)
            return {"ok": True}
        finally:
            c.close()

    @app.post("/api/oefen/stuk/{stuk_id}/poging")
    def oefen_poging(stuk_id: int, data: dict):
        c = con()
        try:
            r = oefenstukken.poging(c, stuk_id, float(data.get("score", 0)), float(data.get("max", 0)), data.get("details") or {})
            k = data.get("knoop") or {}
            r["meester"] = None
            if k.get("vak") and k.get("knoop") and float(data.get("max") or 0) and \
                    float(data.get("score", 0)) / float(data["max"]) >= 0.7 and \
                    oefenstukken.niveau_gehaald(c, k["vak"], k["knoop"], 2):
                r["meester"] = {"niveau": 2, "naam": oefenstukken.NIVEAUS[1]}
            return r
        finally:
            c.close()

    @app.post("/api/oefen/duel")
    def oefen_duel(data: dict):
        c = con()
        try:
            return oefenstukken.duel(c, _bereik(data)["vakken"], max(4, min(40, int(data.get("rondes") or 12))))
        finally:
            c.close()

    @app.post("/api/oefen/duel/antwoord")
    def oefen_duel_antwoord(data: dict):
        from datetime import date as _d
        c = con()
        try:
            oefenen.zorg_voor_schema(c)
            for item in data.get("antwoorden") or []:
                oefenstukken.arrest_antwoord(c, int(item["id"]), bool(item.get("goed")))
            goed = sum(bool(i.get("goed")) for i in data.get("antwoorden") or [])
            xp = goed * 8
            if data.get("antwoorden"):
                c.execute("INSERT INTO oefen_log (tijd, dag, vraag_id, modus, score, xp) VALUES (?,?,?,?,?,?)",
                          (db.nu(), _d.today().isoformat(), None, "duel", goed / len(data["antwoorden"]), xp))
                c.commit()
            return {"xp": xp, "stand": oefenen.stand(c)}
        finally:
            c.close()

    from . import planning as plan

    @app.get("/planning", response_class=HTMLResponse)
    def planningpagina():
        return (STATIC / "planning.html").read_text(encoding="utf-8")

    @app.get("/api/planning")
    def planning_overzicht():
        c = con()
        try:
            return plan.overzicht(c)
        finally:
            c.close()

    @app.post("/api/planning/taak/{taak_id}")
    def planning_taak(taak_id: int, data: dict):
        c = con()
        try:
            r = plan.werk_bij(c, taak_id, data)
        finally:
            c.close()
        if data.get("klaar"):
            gebeurtenis("taak_afgevinkt", titel=r.get("titel", ""), vak=r.get("vak") or "")
        return r

    @app.get("/api/rooster")
    def rooster_status():
        from . import rooster
        c = con()
        try:
            r = c.execute("SELECT waarde FROM meta WHERE sleutel = 'rooster_laatst'").fetchone()
            return {"url": rooster.url(c), "laatst": r[0] if r else None}
        finally:
            c.close()

    @app.post("/api/rooster")
    def rooster_koppel(data: dict):
        from . import rooster
        c = con()
        try:
            try:
                rooster.zet_url(c, str(data.get("url") or ""))
            except ValueError as e:
                raise HTTPException(400, str(e))
            if not rooster.url(c):
                return {"melding": "Koppeling met MyTimetable verwijderd."}
            try:
                return {"melding": rooster.synchroniseer(c, rooster.url(c), log=verwerker.melding)}
            except Exception as e:
                raise HTTPException(400, f"Rooster ophalen mislukt: {str(e)[:200]}")
        finally:
            c.close()

    @app.post("/api/planning/inhalen")
    def planning_inhalen(data: dict):
        c = con()
        try:
            plan.reserve(c, "voor het verplaatsen van achterstallige taken")
            return {"verplaatst": plan.achterstand_naar(c, str(data.get("datum")))}
        finally:
            c.close()

    @app.post("/api/planning/herstel")
    def planning_herstel(data: dict):
        c = con()
        try:
            return {"melding": plan.herstel(c, data.get("reserve"))}
        finally:
            c.close()

    @app.get("/api/planning/agenda.ics")
    def planning_ics():
        from fastapi.responses import Response
        c = con()
        try:
            return Response(plan.ics(c), media_type="text/calendar",
                            headers={"Content-Disposition": 'attachment; filename="studieplanning.ics"'})
        finally:
            c.close()

    @app.get("/api/oefen/meesterpad")
    def oefen_meesterpad(vak: str):
        c = con()
        try:
            return oefenstukken.meesterpad(c, vak)
        finally:
            c.close()

    @app.get("/api/claude/koppeling")
    def claude_koppeling():
        from .cli import claude_status
        return claude_status(cfg)

    @app.post("/api/claude/koppel")
    def claude_koppel():
        from .cli import koppel_claude, claude_status
        return {"meldingen": koppel_claude(cfg), **claude_status(cfg)}

    @app.post("/api/claude/open")
    def claude_openen():
        """Zet Claude Desktop op de voorgrond (of start hem). De opdracht staat dan al op het klembord."""
        import os
        import subprocess
        lokaal = Path(os.environ.get("LOCALAPPDATA", ""))
        kandidaten = [lokaal / "AnthropicClaude" / "claude.exe", lokaal / "Claude" / "claude.exe",
                      lokaal / "Programs" / "Claude" / "Claude.exe", Path(os.environ.get("ProgramFiles", "")) / "Claude" / "Claude.exe"]
        for exe in kandidaten:
            if exe.is_file():
                subprocess.Popen([str(exe)], close_fds=True)
                return {"ok": True}
        if os.name == "nt":
            try:
                os.startfile("claude://")      # Claude Desktop meldt zich aan voor claude://-links
                return {"ok": True}
            except OSError:
                pass
        return {"ok": False}

    @app.get("/api/voortgang")
    def voortgang(vak: str):
        c = con()
        try:
            return {"html": render(materiaal.voortgang(c, vak))}
        finally:
            c.close()

    # ------------------------------------------------------------ Canvas
    @app.get("/api/canvas/status")
    def canvas_status():
        return {"url": cfg.canvas_url, **canvas_browser.status(cfg, cfg.canvas_url), "taken": taken}

    @app.post("/api/canvas/url")
    def canvas_url(data: dict):
        zet_canvas_url(cfg, str(data.get("url", "")))
        return {"url": cfg.canvas_url}

    @app.post("/api/canvas/inloggen")
    def canvas_inloggen():
        if not cfg.canvas_url:
            raise HTTPException(400, "Vul eerst het Canvas-adres in.")
        def run():
            if not canvas_browser.inloggen(cfg, cfg.canvas_url, log=verwerker.melding):
                raise RuntimeError("niet ingelogd")
            zet_uitgelogd("canvas", False)
        achtergrond("inloggen", run)
        return {"ok": True}

    @app.get("/api/canvas/vakken")
    def canvas_vakken():
        try:
            with canvas_browser.canvas_verbinding(cfg, cfg.canvas_url) as cv:
                return [{"id": v["id"], "naam": v.get("name", ""), "code": v.get("course_code", "")} for v in cv.vakken()]
        except canvasmod.NietIngelogd as e:
            raise HTTPException(401, str(e))

    @app.post("/api/canvas/koppel")
    def canvas_koppel(data: dict):
        c = con()
        try:
            cid = data.get("course_id")
            return {"melding": canvasmod.koppel(c, str(data["vak"]), int(cid) if cid else None)}
        finally:
            c.close()

    ophaal_uitslag: dict = {}

    def ophalen_alles(alleen: str | None = None, vak: str | None = None) -> None:
        """Haalt nieuwe bestanden op uit Canvas en/of Panopto, voor alle gekoppelde vakken of voor één vak."""
        from . import panopto
        staat["laatste_ophalen"] = time.strftime("%H:%M")
        activiteit.update({"stap": "Starten…", "vak": "", "download": None, "regels": []})
        try:
            from . import rooster as _rooster
            _c = con()
            try:
                if _rooster.url(_c) and "rooster" not in plugins_uit(_c):
                    activiteit["stap"] = "Rooster ophalen uit MyTimetable"
                    _rooster.synchroniseer(_c, _rooster.url(_c), log=verwerker.melding)
            finally:
                _c.close()
        except Exception as _e:
            verwerker.melding(f"Rooster (MyTimetable) bijwerken mislukt: {str(_e)[:160]}")

        def meld(tekst: str) -> None:
            activiteit["regels"] = (activiteit["regels"] + [f"{time.strftime('%H:%M:%S')}  {tekst}"])[-12:]
            verwerker.melding(tekst)

        def stap(tekst: str, vak_naam: str = "") -> None:
            activiteit.update({"stap": tekst, "vak": vak_naam})
        uitslag = {"vak": vak, "canvas": None, "panopto": None, "fouten": [], "klaar": False}
        ophaal_uitslag.clear(); ophaal_uitslag.update(uitslag)
        # Inactieve vakken worden niet doorzocht, tenzij je ze zelf los ophaalt.
        filter_sql, args = (" AND naam = ?", (vak,)) if vak else (" AND COALESCE(actief, 1) = 1", ())
        c = con()
        clips: dict[str, list[dict]] = {}   # Panopto-video's die in Canvas staan (kennisclips)
        lti_plekken: dict[str, list[dict]] = {}   # ingesloten video's waarvan Canvas het adres niet geeft
        try:
            if alleen in (None, "canvas"):
                namen = [r["naam"] for r in c.execute(f"SELECT naam FROM vakken WHERE canvas_course_id IS NOT NULL{filter_sql}", args)]
                if namen and cfg.canvas_url:
                    try:
                        stap("Verbinden met Canvas…")
                        with canvas_browser.canvas_verbinding(cfg, cfg.canvas_url) as cv:
                            for naam in namen:
                                try:
                                    stap("Canvas: bestanden in de modules zoeken en downloaden", naam)
                                    n = canvasmod.synchroniseer(cfg, c, naam, cv, log=meld)
                                    ophaal_uitslag["canvas"] = (ophaal_uitslag["canvas"] or 0) + n
                                except canvasmod.NietIngelogd:
                                    raise
                                except Exception as e:
                                    meld(f"Canvas ({naam}): {e}")
                                    ophaal_uitslag["fouten"].append(f"Canvas: {e}")
                                try:
                                    stap("Canvas: studiebronnen lezen", naam)
                                    n = canvasmod.importeer_studiebronnen(cfg, c, naam, cv, log=meld,
                                                                          juridisch=plg.pakket_actief(c, cfg.basis))
                                    ophaal_uitslag["canvas"] = (ophaal_uitslag["canvas"] or 0) + n
                                except canvasmod.NietIngelogd:
                                    raise
                                except Exception as e:
                                    meld(f"Studiebronnen ({naam}): {e}")
                                try:
                                    stap("Canvas: pagina's, aankondigingen en modules doorzoeken op video's", naam)
                                    vak_id = db.vak_of_fout(c, naam)["canvas_course_id"]
                                    clips[naam] = cv.panopto_verwijzingen(vak_id, log=meld)
                                    lti_plekken[naam] = list(getattr(cv, "onopgelost", []))
                                    meld(f"{naam}: {len(clips[naam])} Panopto-video('s) in Canvas gevonden"
                                                      + (f", plus {len(lti_plekken[naam])} pagina('s) met een ingesloten "
                                                         "video die in de browser bekeken worden." if lti_plekken[naam] else "."))
                                except canvasmod.NietIngelogd:
                                    raise
                                except Exception as e:
                                    meld(f"Kennisclips zoeken ({naam}): {e}")
                        zet_uitgelogd("canvas", False)
                    except canvasmod.NietIngelogd as e:
                        meld(f"Canvas: {e}")
                        zet_uitgelogd("canvas", True)
                        ophaal_uitslag["fouten"].append("Canvas: niet ingelogd. Log in via het tabblad Canvas.")
                    except Exception as e:   # bv. geen internet: Panopto toch nog proberen
                        meld(f"Canvas: {e}")
                        ophaal_uitslag["fouten"].append("Canvas niet bereikbaar. Controleer je internetverbinding.")
                elif alleen == "canvas" and not vak:
                    meld("Nog geen vakken aan Canvas gekoppeld.")
            # Ingesloten video's zonder zichtbaar adres: in een onzichtbare browser opzoeken.
            for naam, plekken in lti_plekken.items():
                if not plekken:
                    continue
                try:
                    stap("Ingesloten video's openen in een onzichtbare browser", naam)
                    extra = canvas_browser.los_lti_op(cfg, c, cfg.canvas_url, plekken, log=meld)
                    bekend = {v["id"] for v in clips.get(naam, [])}
                    clips.setdefault(naam, []).extend(v for v in extra if v["id"] not in bekend)
                except Exception as e:
                    meld(f"Kennisclips via browser ({naam}): {str(e).splitlines()[0][:200]}")
            # Kennisclips downloaden ná het sluiten van de Canvas-verbinding (downloads kunnen lang duren).
            for naam, lijst in clips.items():
                if not lijst:
                    continue
                try:
                    stap(f"Kennisclips downloaden ({len(lijst)} gevonden in Canvas)", naam)
                    n = panopto.kennisclips(cfg, c, naam, lijst, log=meld)
                    zet_uitgelogd("panopto", False)
                    ophaal_uitslag["panopto"] = (ophaal_uitslag["panopto"] or 0) + n
                except canvasmod.NietIngelogd as e:
                    meld(f"Panopto: {e}")
                    zet_uitgelogd("panopto", True)
                    ophaal_uitslag["fouten"].append("Kennisclips: niet ingelogd bij Panopto. Log in via het tabblad Panopto.")
                    break
                except Exception as e:
                    meld(f"Kennisclips ({naam}): {e}")
                    ophaal_uitslag["fouten"].append(f"Kennisclips: {e}")
            if alleen in (None, "panopto"):
                namen = [r["naam"] for r in c.execute(f"SELECT naam FROM vakken WHERE panopto_url IS NOT NULL{filter_sql}", args)]
                for naam in namen:
                    try:
                        stap("Panopto: map met hoorcolleges bekijken en nieuwe opnames downloaden", naam)
                        n = panopto.synchroniseer(cfg, c, naam, log=meld)
                        zet_uitgelogd("panopto", False)
                        ophaal_uitslag["panopto"] = (ophaal_uitslag["panopto"] or 0) + (n or 0)
                    except canvasmod.NietIngelogd as e:
                        meld(f"Panopto: {e}")
                        zet_uitgelogd("panopto", True)
                        ophaal_uitslag["fouten"].append("Panopto: niet ingelogd. Log in via het tabblad Panopto.")
                        break
                    except Exception as e:
                        meld(f"Panopto ({naam}): {e}")
                        import requests
                        ophaal_uitslag["fouten"].append(
                            "Panopto niet bereikbaar. Controleer je internetverbinding."
                            if isinstance(e, requests.exceptions.ConnectionError) else f"Panopto: {e}")
                if not namen and alleen == "panopto" and not vak:
                    meld("Nog bij geen enkel vak een Panopto-map ingesteld.")
        finally:
            c.close()
            ophaal_uitslag["klaar"] = True
            activiteit.update({"stap": "", "vak": "", "download": None})
        verwerker.maak_wakker()
        gebeurtenis("ophalen_klaar", aantal=(ophaal_uitslag.get("panopto") or 0), fouten=len(ophaal_uitslag.get("fouten", [])))

    @app.post("/api/vak/actief")
    def vak_actief(data: dict):
        c = con()
        try:
            v = db.vak_of_fout(c, str(data.get("vak") or ""))
            c.execute("UPDATE vakken SET actief = ? WHERE id = ?", (1 if data.get("actief") else 0, v["id"]))
            c.commit()
            return {"ok": True}
        finally:
            c.close()

    @app.post("/api/vak/ophalen")
    def vak_ophalen(data: dict):
        naam = str(data.get("vak") or "")
        c = con()
        try:
            v = db.vak_of_fout(c, naam)
        except ValueError as e:
            raise HTTPException(404, str(e))
        finally:
            c.close()
        if not v["canvas_course_id"] and not v["panopto_url"]:
            raise HTTPException(400, "Dit vak is nog niet aan Canvas of Panopto gekoppeld.")
        if taken.get("ophalen") == "bezig":
            raise HTTPException(409, "Er wordt al opgehaald. Wacht even tot dat klaar is.")
        achtergrond("ophalen", lambda: ophalen_alles(None, v["naam"]))
        return {"ok": True}

    @app.get("/api/vak/ophalen")
    def vak_ophalen_status():
        return {"taak": taken.get("ophalen"), **ophaal_uitslag}

    @app.post("/api/ophalen")
    def ophalen():
        achtergrond("ophalen", lambda: ophalen_alles())
        return {"ok": True}

    @app.post("/api/canvas/ophalen")
    def canvas_ophalen():
        achtergrond("ophalen", lambda: ophalen_alles("canvas"))
        return {"ok": True}

    # ------------------------------------------------------------ Panopto
    def panopto_basis() -> str:
        from . import panopto
        c = con()
        r = c.execute("SELECT panopto_url FROM vakken WHERE panopto_url IS NOT NULL LIMIT 1").fetchone()
        c.close()
        return panopto.basis_url(r["panopto_url"] if r else None)

    @app.get("/api/panopto/status")
    def panopto_status():
        from . import panopto
        basis = panopto_basis()
        c = con()
        try:
            r = c.execute("SELECT panopto_url FROM vakken WHERE panopto_url IS NOT NULL AND COALESCE(actief, 1) = 1").fetchone()
        finally:
            c.close()
        st = panopto.status(cfg, basis, panopto.map_id(r[0]) if r else None)
        zet_uitgelogd("panopto", not st.get("ingelogd") and "bereikbaar" not in st.get("reden", ""))
        return {"basis": basis, **st, "taken": taken}

    @app.post("/api/panopto/inloggen")
    def panopto_inloggen():
        from . import panopto

        def run():
            if not panopto.inloggen(cfg, panopto_basis(), log=verwerker.melding):
                raise RuntimeError("niet ingelogd bij Panopto")
            zet_uitgelogd("panopto", False)
        achtergrond("inloggen", run)
        return {"ok": True}

    @app.post("/api/panopto/vak")
    def panopto_vak(data: dict):
        from . import panopto
        c = con()
        try:
            return {"melding": panopto.stel_in(c, str(data["vak"]), data.get("url"), data.get("week1_start"))}
        except ValueError as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    @app.post("/api/panopto/markeer")
    def panopto_markeer(data: dict):
        from . import panopto
        c = con()
        try:
            return {"melding": panopto.markeer_bestaande(cfg, c, str(data["vak"]))}
        except (ValueError, canvasmod.NietIngelogd) as e:
            raise HTTPException(400, str(e))
        finally:
            c.close()

    @app.post("/api/panopto/ophalen")
    def panopto_ophalen():
        achtergrond("ophalen", lambda: ophalen_alles("panopto"))
        return {"ok": True}

    # ------------------------------------------------------------ automatisch ophalen
    inst_pad = cfg.basis / "instellingen.json"

    STANDAARD_INST = {"auto_ophalen": False, "interval_uren": 6, "laatste_auto": 0, "bij_openen": True}

    def instellingen() -> dict:
        try:
            d = {**STANDAARD_INST, **json.loads(inst_pad.read_text(encoding="utf-8"))}
        except Exception:
            d = dict(STANDAARD_INST)
        d["autostart"] = autostart_pad().exists() if autostart_pad() else False
        return d

    def bewaar_instellingen(d: dict) -> None:
        inst_pad.write_text(json.dumps(d), encoding="utf-8")

    @app.get("/api/instellingen")
    def get_instellingen():
        return instellingen()

    @app.post("/api/instellingen")
    def set_instellingen(data: dict):
        d = instellingen()
        if "bij_openen" in data:
            d["bij_openen"] = bool(data["bij_openen"])
        if "autostart" in data:
            zet_autostart(bool(data["autostart"]))
            d["autostart"] = bool(data["autostart"])
        if "auto_ophalen" in data:
            d["auto_ophalen"] = bool(data["auto_ophalen"])
        if "interval_uren" in data:
            d["interval_uren"] = max(1, min(48, int(data["interval_uren"])))
        bewaar_instellingen(d)
        return d

    def automatisch():
        time.sleep(60)  # eerst rustig opstarten
        while True:
            d = instellingen()
            if d["auto_ophalen"] and time.time() - d.get("laatste_auto", 0) >= d["interval_uren"] * 3600 \
                    and taken.get("ophalen") != "bezig":
                d["laatste_auto"] = time.time()
                bewaar_instellingen(d)
                verwerker.melding("Automatisch ophalen uit Canvas en Panopto…")
                taken["ophalen"] = "bezig"
                try:
                    ophalen_alles()
                    taken["ophalen"] = "klaar"
                except Exception as e:
                    taken["ophalen"] = f"fout: {e}"
                    verwerker.melding(f"Automatisch ophalen mislukt: {e}")
            time.sleep(300)

    threading.Thread(target=automatisch, daemon=True, name="studiehulp-auto").start()

    def inlogwacht():
        """Elke 30 minuten kijken of je nog bij Canvas en Panopto bent ingelogd; zo niet, een melding."""
        from . import panopto
        time.sleep(120)
        while True:
            if taken.get("ophalen") != "bezig" and taken.get("inloggen") != "bezig":
                try:
                    if cfg.canvas_url:
                        s = canvas_browser.status(cfg, cfg.canvas_url)
                        if s.get("ingelogd"):
                            zet_uitgelogd("canvas", False)
                        elif not re.search(r"bereikbaar|bezig|geen adres", s.get("reden", ""), re.I):
                            zet_uitgelogd("canvas", True)
                    c = con()
                    try:
                        met_panopto = c.execute("SELECT panopto_url FROM vakken WHERE panopto_url IS NOT NULL AND COALESCE(actief, 1) = 1").fetchone()
                    finally:
                        c.close()
                    if met_panopto:
                        s = panopto.status(cfg, panopto_basis(), panopto.map_id(met_panopto[0]))
                        if s.get("ingelogd"):
                            zet_uitgelogd("panopto", False)
                        elif "bereikbaar" not in s.get("reden", ""):
                            zet_uitgelogd("panopto", True)
                except Exception:
                    pass
            time.sleep(1800)

    threading.Thread(target=inlogwacht, daemon=True, name="studiehulp-inlogwacht").start()

    laatste_controle = {"tijd": 0.0}

    def controleer_als_nodig(minuten: int = 0) -> None:
        """Bij openen: kijken of er iets nieuws is in Canvas/Panopto (niet vaker dan elke `minuten`)."""
        if not instellingen()["bij_openen"] or taken.get("ophalen") == "bezig":
            return
        if time.time() - laatste_controle["tijd"] < minuten * 60:
            return
        laatste_controle["tijd"] = time.time()
        c = con()
        iets = c.execute("SELECT 1 FROM vakken WHERE canvas_course_id IS NOT NULL OR panopto_url IS NOT NULL").fetchone()
        c.close()
        if iets:
            verwerker.melding("Controleren op nieuwe bestanden in Canvas en Panopto…")
            try:
                achtergrond("ophalen", lambda: ophalen_alles())
            except HTTPException:
                pass

    threading.Timer(6, controleer_als_nodig).start()

    def pictogramtekst():
        while True:
            st = verwerker.status
            if st["bezig"] and st["huidig"]:
                tekst = f"Collegio: {st['huidig']} {st['procent']:.0f}%"
                if st.get("resterend"):
                    tekst += f" (nog ~{max(1, st['resterend'] // 60)} min)"
            elif taken.get("ophalen") == "bezig":
                tekst = "Collegio: nieuwe bestanden ophalen…"
            else:
                tekst = "Collegio: alles bijgewerkt"
            SCHIL.zet_titel(tekst)
            time.sleep(5)

    threading.Thread(target=pictogramtekst, daemon=True).start()

    # ------------------------------------------------------------ download via link
    @app.post("/api/download-link")
    def download_link(data: dict):
        from .video import download
        url, vak, week = str(data.get("url", "")).strip(), str(data.get("vak", "")).strip(), int(data.get("week", 0))
        if not url or not vak:
            raise HTTPException(400, "Vul een link en een vak in.")
        # Panopto-link (kennisclip, webcast, college): via de opgeslagen Panopto-inlog, met de titel uit Panopto.
        from . import panopto
        ids = panopto.panopto_ids_in(url)
        if ids:
            basis, vid = ids[0]
            v = {"id": vid, "basis": basis, "context": f"Week {week}" if week else "", "hint": ""}
            achtergrond("download", lambda: (panopto.kennisclips(cfg, con(), vak, [v], log=verwerker.melding),
                                             verwerker.maak_wakker()))
            return {"ok": True}
        achtergrond("download", lambda: (download(cfg, url, vak, week, browser=data.get("browser") or "firefox",
                                                  log=verwerker.melding), verwerker.maak_wakker()))
        return {"ok": True}

    @app.exception_handler(HTTPException)
    async def fout(request, exc: HTTPException):
        return JSONResponse({"fout": exc.detail}, status_code=exc.status_code)

    # Vangnet: nooit een kale 'Internal Server Error', altijd een leesbare melding voor de interface.
    @app.exception_handler(ValueError)
    async def fout_waarde(request, exc: ValueError):
        return JSONResponse({"fout": str(exc)}, status_code=400)

    @app.exception_handler(FileNotFoundError)
    async def fout_bestand(request, exc: FileNotFoundError):
        return JSONResponse({"fout": "Het bestand is niet (meer) gevonden. Is het verplaatst of verwijderd?"}, status_code=404)

    @app.exception_handler(Exception)
    async def fout_onverwacht(request, exc: Exception):
        verwerker.melding(f"Onverwachte fout bij {request.url.path}: {exc}")
        return JSONResponse({"fout": f"Er ging iets mis: {exc}"}, status_code=500)

    return app


# ------------------------------------------------------------------ venster en starter

GEEN_CONSOLE = 0x08000000 if sys.platform == "win32" else 0  # CREATE_NO_WINDOW


def _edge_pad() -> str | None:
    for basis in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if basis:
            p = Path(basis) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if p.exists():
                return str(p)
    return shutil.which("msedge")


def _venster_profiel() -> Path:
    from .config import data_map
    return data_map() / ".app-venster"


def _vergeet_oud_icoon(profiel: Path) -> None:
    """Edge onthoudt het oude logo (favicon-database en cache van het venster). Eenmalig wissen, als Edge-venster dicht is."""
    vlag = profiel / ".icoon-v3"
    if vlag.exists() or not profiel.exists():
        return
    try:
        for p in [*profiel.glob("Default/Favicons*"), profiel / "Default" / "Cache", profiel / "Default" / "Code Cache"]:
            if p.is_dir():
                shutil.rmtree(p, ignore_errors=True)
            elif p.exists():
                p.unlink()
        vlag.write_text("1", encoding="utf-8")
    except OSError:
        pass   # Edge-venster staat nog open: volgende keer


def open_venster() -> None:
    from . import venster
    if venster.GEPLAND["ja"] and not venster._KAPOT["ja"]:
        if not venster.toon():
            venster.TOON_NA_START["ja"] = True   # nog aan het opstarten: toon zodra het venster er is
        return
    edge = _edge_pad()
    if edge:
        _vergeet_oud_icoon(_venster_profiel())
        subprocess.Popen([edge, f"--app={ADRES}", f"--user-data-dir={_venster_profiel()}", "--window-size=1280,860",
                          "--no-first-run", "--no-default-browser-check"], creationflags=GEEN_CONSOLE)
    else:
        webbrowser.open(ADRES)


def sluit_vensters() -> None:
    """Sluit het Studiehulp-venster en eventuele inlogvensters (alleen Edge-processen met onze eigen profielen;
    je gewone Edge blijft open)."""
    if sys.platform != "win32":
        return
    ps = ("Get-CimInstance Win32_Process -Filter \"Name='msedge.exe' OR Name='chrome.exe'\" | "
          "Where-Object { $_.CommandLine -like '*.app-venster*' -or $_.CommandLine -like '*.canvas-profiel*' } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=15, creationflags=GEEN_CONSOLE)
    except Exception:
        pass


def _scripts_map() -> Path:
    return Path(sys.executable).parent


def starter() -> Path:
    """Collegio.exe (eigen naam en icoon) als die er is, anders de oude studiehulp-app.exe."""
    eigen = _scripts_map() / "Collegio.exe"
    return eigen if eigen.exists() else _scripts_map() / "studiehulp-app.exe"


def installeer_starter() -> bool:
    """Zet Collegio.exe uit de programmamap in de Scripts-map van de venv (of werkt hem bij)."""
    if sys.platform != "win32":
        return False
    bron = Path(__file__).resolve().parent / "bin" / "Collegio.exe"
    doel = _scripts_map() / "Collegio.exe"
    try:
        if not bron.exists() or (doel.exists() and doel.read_bytes() == bron.read_bytes()):
            return False
        shutil.copy2(bron, doel)
        return True
    except OSError:
        return False   # in gebruik: volgende start


def autostart_pad() -> Path | None:
    if sys.platform != "win32" or not os.environ.get("APPDATA"):
        return None
    return Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup" / "Collegio.lnk"


def zet_autostart(aan: bool) -> None:
    pad = autostart_pad()
    if pad is None:
        return
    if not aan:
        pad.unlink(missing_ok=True)
        return
    exe = starter()
    ps = ("$s = New-Object -ComObject WScript.Shell; "
          f"$l = $s.CreateShortcut('{pad}'); $l.TargetPath = '{exe}'; $l.Arguments = '--verborgen'; "
          f"$l.WorkingDirectory = '{exe.parent.parent.parent}'; $l.Save()")
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], timeout=20, creationflags=GEEN_CONSOLE)


PROGRAMMAMAP = Path(__file__).resolve().parent.parent   # ...\studiehulp (met pyproject.toml)


def _afhankelijkheden() -> list[str]:
    import tomllib
    try:
        d = tomllib.loads((PROGRAMMAMAP / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        return list(d.get("dependencies", [])) + list(d.get("optional-dependencies", {}).get("gpu", []))
    except Exception:
        return []


def slide_kop(tekst: str | None, nr: int) -> str:
    """Leesbare titel van een slide: eerste regel met echte woorden, zonder opsommingstekens of losse nummers."""
    for regel in (tekst or "").splitlines():
        r = re.sub(r"^[\s•·▪◦‣\-–—*>]+", "", regel).strip()
        if len(re.findall(r"[^\W\d_]", r)) >= 3 and not re.fullmatch(r"[IVXLC]+\.?", r):
            return r
    return f"Slide {nr}"


def code_stempel() -> dict:
    """Laatste wijzigingstijd van de programmabestanden, en de lijst onderdelen uit pyproject.toml."""
    pakket = Path(__file__).resolve().parent
    bestanden = [*pakket.glob("*.py"), *(pakket / "static").glob("*"), PROGRAMMAMAP / "pyproject.toml"]
    tijd = max((f.stat().st_mtime for f in bestanden if f.exists()), default=0)
    return {"tijd": tijd, "afhankelijkheden": sorted(_afhankelijkheden())}


def installeer_afhankelijkheden() -> tuple[bool, str]:
    """Installeert ontbrekende onderdelen. Bewust níet 'pip install -e .': dat herschrijft de .exe-bestanden,
    en die zijn op Windows vergrendeld zolang de app of Claude Desktop ze gebruikt."""
    pyexe = Path(sys.executable)
    if pyexe.name.lower() == "pythonw.exe" and pyexe.with_name("python.exe").exists():
        pyexe = pyexe.with_name("python.exe")
    r = subprocess.run([str(pyexe), "-m", "pip", "install", "--quiet", *_afhankelijkheden()],
                       capture_output=True, text=True, creationflags=GEEN_CONSOLE)
    return r.returncode == 0, (r.stdout or "") + (r.stderr or "")


def start_nieuw_exemplaar() -> None:
    exe = starter()
    cmd = [str(exe), "--na-herstart"] if exe.exists() else [sys.executable, "-m", "studiehulp.app", "--na-herstart"]
    vlaggen = (0x00000008 | 0x00000200) if sys.platform == "win32" else 0   # DETACHED_PROCESS | NEW_PROCESS_GROUP
    subprocess.Popen(cmd, creationflags=vlaggen, close_fds=True, cwd=str(PROGRAMMAMAP))


def _draait_al() -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"{ADRES}/api/ping", timeout=1.5) as r:
            return b"studiehulp" in r.read()
    except Exception:
        return False


def _registreer_protocol() -> None:
    """Zodat de knop Installeren op de winkelwebsite (collegio://installeren?id=...) Collegio opent. Alleen voor deze gebruiker."""
    if sys.platform != "win32":
        return
    try:
        import winreg
        exe = starter()
        if not exe.exists():
            return
        basis = r"Software\Classes\collegio"
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, basis) as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, "URL:Collegio")
            winreg.SetValueEx(k, "URL Protocol", 0, winreg.REG_SZ, "")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, basis + r"\DefaultIcon") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, str(STATIC / "logo.ico"))
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, basis + r"\shell\open\command") as k:
            winreg.SetValueEx(k, "", 0, winreg.REG_SZ, f'"{exe}" "%1"')
    except Exception as e:  # noqa: BLE001
        print("collegio:// registreren mislukt:", e)


def _installatieverzoek() -> str | None:
    """Plugin-id uit een collegio://installeren?id=... op de opdrachtregel."""
    import urllib.parse
    for a in sys.argv[1:]:
        if a.lower().startswith("collegio://"):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(a).query)
            pid = (q.get("id") or [""])[0]
            from .plugins import ID_RE
            return pid if ID_RE.match(pid) else None
    return None


def _post_json(pad: str, data: dict) -> None:
    import urllib.request
    try:
        urllib.request.urlopen(urllib.request.Request(f"{ADRES}{pad}", data=json.dumps(data).encode(), method="POST",
                                                      headers={"Content-Type": "application/json"}), timeout=5)
    except Exception:
        pass


def _post_lokaal(pad: str) -> None:
    import urllib.request
    try:
        urllib.request.urlopen(urllib.request.Request(f"{ADRES}{pad}", data=b"{}", method="POST",
                                                      headers={"Content-Type": "application/json"}), timeout=5)
    except Exception:
        pass


def _icoon_afbeelding():
    from PIL import Image, ImageDraw
    try:
        img = Image.open(STATIC / "logo-256.png").convert("RGBA")
        origineel = img.save

        def bewaar(fp, format=None, **kw):   # pystray maakt op Windows een .ico: geef de handgetekende formaten mee
            if str(format or "").upper() == "ICO" and (STATIC / "logo.ico").exists():
                fp.write((STATIC / "logo.ico").read_bytes())
            else:
                origineel(fp, format=format, **kw)
        img.save = bewaar
        return img
    except Exception:
        pass
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=(31, 99, 224, 255))
    # eenvoudig boekje
    d.rounded_rectangle((17, 14, 47, 50), radius=3, outline=(255, 255, 255, 255), width=4)
    d.line((22, 14, 22, 50), fill=(255, 255, 255, 255), width=4)
    d.line((28, 24, 41, 24), fill=(255, 255, 255, 255), width=3)
    return img


def main() -> None:
    from .config import zorg_voor_mappen
    basis = zorg_voor_mappen()
    # Zonder consolevenster (pythonw) zijn stdout/stderr None: schrijf naar een logbestand.
    if sys.stdout is None or sys.stderr is None or "--log" in sys.argv:
        logf = open(basis / "studiehulp-app.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stderr = logf
    verborgen = "--verborgen" in sys.argv or "--geen-venster" in sys.argv
    if "--na-herstart" in sys.argv:   # wachten tot het oude exemplaar echt weg is
        for _ in range(60):
            if not _draait_al():
                break
            time.sleep(0.5)
    verzoek = _installatieverzoek()
    # Gestart via de oude studiehulp-app.exe? Dan door naar Collegio.exe (eigen naam en icoon).
    if sys.platform == "win32" and not os.environ.get("COLLEGIO_STARTER") and not os.environ.get("COLLEGIO_TERUGVAL"):
        installeer_starter()
        eigen = _scripts_map() / "Collegio.exe"
        if eigen.exists():
            try:
                subprocess.Popen([str(eigen), *sys.argv[1:]], close_fds=True, cwd=str(PROGRAMMAMAP),
                                 creationflags=0x00000008 | 0x00000200)
                return
            except OSError:
                pass
    if _draait_al():
        if verzoek:
            _post_json("/api/plugins/verzoek", {"id": verzoek})
        elif not verborgen:
            _post_lokaal("/api/venster")   # de draaiende app opent het venster (en controleert op nieuws)
        return
    threading.Thread(target=_registreer_protocol, daemon=True).start()

    import uvicorn
    from . import venster
    app = _maak_app()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=POORT, log_config=None, access_log=False))
    installeer_starter()

    try:
        import pystray
        _icoon_afbeelding()
    except Exception:
        pystray = None

    threading.Thread(target=server.run, daemon=True, name="studiehulp-server").start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    if verzoek:
        threading.Timer(2.5, lambda: _post_json("/api/plugins/verzoek", {"id": verzoek})).start()

    if pystray is not None:
        menu = pystray.Menu(
            pystray.MenuItem("Collegio openen", lambda: open_venster(), default=True),
            pystray.MenuItem("Nu ophalen uit Canvas en Panopto", lambda: _post_lokaal("/api/ophalen")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Afsluiten", lambda: SCHIL.stop()),
        )
        SCHIL.icoon = pystray.Icon("studiehulp", _icoon_afbeelding(), "Collegio", menu)

    def pictogram() -> None:
        try:
            SCHIL.icoon.run()   # blijft hier tot Afsluiten
        except Exception as e:  # pictogram lukt niet: app blijft gewoon draaien zonder
            print(f"Systeemvakpictogram niet beschikbaar: {e}", file=sys.stderr)
            SCHIL.icoon = None

    if venster.beschikbaar():
        # Eigen venster (WebView2) op de hoofdthread; het pictogram draait ernaast.
        venster.zet_app_id()
        venster.GEPLAND["ja"] = True
        if SCHIL.icoon is not None:
            threading.Thread(target=pictogram, daemon=True, name="systeemvak").start()
        toon = not verborgen or bool(verzoek)
        ok = venster.draai(ADRES, verborgen=not toon, icoon=STATIC / "logo.ico", opslag=basis / ".venster",
                           bij_verbergen=lambda: threading.Thread(target=_post_lokaal, args=("/api/venster-dicht",),
                                                                  daemon=True).start())
        if not ok:
            venster.GEPLAND["ja"] = False
            if toon:
                open_venster()   # terugval: Edge
        while True:   # venster weg of mislukt: op de achtergrond doordraaien (pictogram blijft)
            time.sleep(3600)

    if not verborgen and not verzoek:
        open_venster()
    if SCHIL.icoon is not None:
        pictogram()
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    main()

"""Het eigen venster van Collegio: de webweergave van Windows (WebView2) via pywebview.

Zo is Collegio een echt programma: eigen icoon in de taakbalk, eigen naam in Taakbeheer (via Collegio.exe),
en geen Edge-venster meer. Lukt het niet (pywebview of WebView2 ontbreekt), dan valt de app terug op het
Edge-appvenster zoals vroeger. Sluiten verbergt het venster; Collegio werkt dan in het systeemvak door.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Callable

_HOOFD = None                    # het hoofdvenster
_GESTART = threading.Event()     # de GUI-lus draait
_MAG_SLUITEN = {"ja": False}
_KAPOT = {"ja": False}           # starten mislukt: terugvallen op Edge
GEPLAND = {"ja": False}          # main() draait het eigen venster
TOON_NA_START = {"ja": False}
APP_ID = "Collegio.App"


def beschikbaar() -> bool:
    if sys.platform != "win32" or _KAPOT["ja"]:
        return False
    try:
        import webview  # noqa: F401
        return True
    except Exception:  # noqa: BLE001 - ontbreekt of pythonnet laadt niet
        return False


def actief() -> bool:
    return _HOOFD is not None and _GESTART.is_set() and not _KAPOT["ja"]


def zet_app_id() -> None:
    """Eigen identiteit in de taakbalk (los van Python en Edge), zodat het icoon en het vastmaken kloppen."""
    import os
    if sys.platform == "win32" and not os.environ.get("COLLEGIO_STARTER"):   # via Collegio.exe is dat al geregeld
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:  # noqa: BLE001
            pass


class Brug:
    """Wat de pagina's mogen vragen aan het venster (window.pywebview.api)."""

    def __init__(self, adres: str, icoon: Path):
        self._adres = adres
        self._icoon = icoon

    def venster(self, url: str, titel: str = "Collegio", breed: int = 1200, hoog: int = 900) -> bool:
        """Opent een tweede Collegio-venster (planning, lezer, oefenen). Alleen voor eigen pagina's."""
        import webbrowser

        import webview
        if not str(url).startswith("/") or str(url).startswith("//"):
            webbrowser.open(str(url))
            return False
        webview.create_window(str(titel)[:80] or "Collegio", self._adres + str(url), width=int(breed), height=int(hoog),
                              min_size=(720, 500), text_select=True, background_color="#F5F6F8", js_api=self)
        return True


def draai(adres: str, verborgen: bool, icoon: Path, opslag: Path, bij_verbergen: Callable[[], None],
          na_start: Callable[[], None] | None = None) -> bool:
    """Draait de vensterlus op de hoofdthread. Geeft False als het niet lukte (dan Edge gebruiken)."""
    global _HOOFD
    try:
        import webview
        webview.settings["ALLOW_DOWNLOADS"] = True
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        brug = Brug(adres, icoon)
        w = webview.create_window("Collegio", adres, width=1280, height=860, min_size=(900, 600), hidden=verborgen,
                                  text_select=True, background_color="#F5F6F8", js_api=brug)

        def sluiten():
            if _MAG_SLUITEN["ja"]:
                return True
            threading.Timer(0.01, w.hide).start()   # verbergen in plaats van sluiten
            try:
                bij_verbergen()
            except Exception:  # noqa: BLE001
                pass
            return False

        w.events.closing += sluiten
        _HOOFD = w
        opslag.mkdir(parents=True, exist_ok=True)

        def gestart():
            _GESTART.set()
            if TOON_NA_START["ja"]:
                TOON_NA_START["ja"] = False
                toon()
            if na_start:
                na_start()
        webview.start(gestart, private_mode=False, storage_path=str(opslag), icon=str(icoon))
        return True
    except Exception as e:  # noqa: BLE001
        print(f"Eigen venster niet beschikbaar, terug naar Edge: {e}", file=sys.stderr)
        _KAPOT["ja"] = True
        _HOOFD = None
        return False


def toon() -> bool:
    """Hoofdvenster tonen en naar voren halen. False als er (nog) geen eigen venster is."""
    if not actief():
        return False
    try:
        _HOOFD.show()
        _HOOFD.restore()
        return True
    except Exception:  # noqa: BLE001
        return False


def sluit_alles() -> None:
    _MAG_SLUITEN["ja"] = True
    if _HOOFD is not None:
        try:
            import webview
            for w in list(webview.windows):
                w.destroy()
        except Exception:  # noqa: BLE001
            pass

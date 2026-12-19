"""Achtergrondverwerking voor de app: verwerkt de inbox en houdt voortgang bij voor de interface."""

from __future__ import annotations

import threading
import time
from collections import deque
from datetime import datetime
from typing import Callable

from .config import Config
from .pipeline import verwerk_alles


class Verwerker(threading.Thread):
    def __init__(self, cfg: Config, interval: int = 30):
        super().__init__(daemon=True, name="studiehulp-verwerker")
        self.cfg = cfg
        self.interval = interval
        self._wakker = threading.Event()
        self._slot = threading.Lock()
        self._t0: float | None = None
        self.log: deque[str] = deque(maxlen=300)
        self.status = {"bezig": False, "huidig": None, "procent": 0.0, "resterend": None, "laatste_run": None}
        # Wordt aangeroepen als een bron klaar is (bijv. om een Windows-melding te tonen).
        self.bij_klaar: Callable[[dict], None] | None = None

    def melding(self, tekst: str) -> None:
        regel = f"{datetime.now():%H:%M:%S}  {tekst}"
        self.log.append(regel)
        # Ook naar een bestand, zodat je (of Claude) achteraf kan nalezen wat er bij het ophalen gebeurde.
        try:
            pad = self.cfg.basis / "studiehulp-activiteit.log"
            if pad.exists() and pad.stat().st_size > 2_000_000:
                pad.replace(pad.with_suffix(".oud.log"))
            with open(pad, "a", encoding="utf-8") as f:
                f.write(f"{datetime.now():%Y-%m-%d} {regel}\n")
        except Exception:
            pass

    def _voortgang(self, code: str, pct: float) -> None:
        if code != self.status["huidig"] or self._t0 is None:
            self._t0 = time.time()
        self.status["huidig"] = code
        self.status["procent"] = round(pct, 1)
        verstreken = time.time() - self._t0
        # Schatting resterende tijd, pas zinvol na een paar procent.
        self.status["resterend"] = int(verstreken * (100 - pct) / pct) if pct >= 3 and verstreken > 20 else None

    def _klaar(self, bron: dict) -> None:
        if self.bij_klaar:
            self.bij_klaar(bron)

    def maak_wakker(self) -> None:
        self._wakker.set()

    def run(self) -> None:
        while True:
            self._wakker.wait(self.interval)
            self._wakker.clear()
            self.verwerk_nu()

    def verwerk_nu(self) -> None:
        if not self._slot.acquire(blocking=False):
            return  # draait al
        try:
            self.status["bezig"] = True
            verwerk_alles(self.cfg, log=self.melding, voortgang=self._voortgang, klaar=self._klaar)
        except Exception as e:  # nooit de thread laten sterven
            self.melding(f"Fout tijdens verwerken: {e}")
        finally:
            self._t0 = None
            self.status.update(bezig=False, huidig=None, procent=0.0, resterend=None,
                               laatste_run=time.strftime("%H:%M"))
            self._slot.release()

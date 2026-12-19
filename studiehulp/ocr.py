"""Tekstherkenning (OCR) voor PDF-pagina's die alleen uit afbeeldingen bestaan.

Sommige PDF's bevatten geen echte tekst, alleen foto's van de pagina's: scans, of exports
zoals de ANS-inzage (jsPDF, één schermafbeelding per pagina). PyMuPDF heeft Tesseract al
ingebouwd; het enige wat nodig is, is het Nederlandse taalmodel (nld.traineddata). Dat wordt
eenmalig gedownload naar <datamap>/tessdata. Er hoeft dus niets apart geïnstalleerd te worden.
"""

from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Callable

from .config import Config

Log = Callable[[str], None]

TAAL = "nld"
MODEL_URL = "https://github.com/tesseract-ocr/tessdata_best/raw/main/{taal}.traineddata"
DPI = 300
OCR_MARKERING = "[tekstherkenning]"

_laatste_poging: dict[str, float] = {}   # niet elke 30 s opnieuw proberen te downloaden


def tessdata(cfg: Config, log: Log = print) -> tuple[Path, str] | None:
    """(map met taalmodellen, taal) of None als er geen model beschikbaar is."""
    map_ = cfg.basis / "tessdata"
    model = map_ / f"{TAAL}.traineddata"
    if model.exists() and model.stat().st_size > 100_000:
        return map_, TAAL
    sleutel = str(model)
    if time.time() - _laatste_poging.get(sleutel, 0) > 3600:
        _laatste_poging[sleutel] = time.time()
        try:
            import requests
            log("Nederlands taalmodel voor tekstherkenning downloaden (eenmalig, ca. 10 MB)…")
            r = requests.get(MODEL_URL.format(taal=TAAL), timeout=120)
            r.raise_for_status()
            if len(r.content) < 100_000:
                raise ValueError("onverwacht klein bestand")
            map_.mkdir(parents=True, exist_ok=True)
            tijdelijk = model.with_suffix(".part")
            tijdelijk.write_bytes(r.content)
            tijdelijk.replace(model)
            return map_, TAAL
        except Exception as e:
            log(f"Taalmodel voor tekstherkenning downloaden mislukt ({e}). Later opnieuw.")
    # Terugval: een eventueel los geïnstalleerde Tesseract.
    try:
        import pymupdf
        eigen = pymupdf.get_tessdata()
        if eigen:
            for taal in (TAAL, "eng"):
                if (Path(eigen) / f"{taal}.traineddata").exists():
                    return Path(eigen), taal
    except Exception:
        pass
    return None


# Het vinkje/kruisje vóór het label wordt door OCR gelezen als 'V', 'V/', '√', 'X', 'x' enz.
_VINKJE_RE = re.compile(r"(?m)^[^\S\n]*(?:\S{1,3}[^\S\n]+)?(?=Juiste antwoord[^\S\n]*$)")
_KRUIS_RE = re.compile(r"(?m)^[^\S\n]*(?:\S{1,3}[^\S\n]+)?(?=Geselecteerd antwoord[^\S\n]*$)")


def _netjes(tekst: str) -> str:
    """Kleine correcties voor bekende OCR-patronen (ANS-inzage: vinkje/kruisje vóór het label)."""
    tekst = _VINKJE_RE.sub("✓ ", tekst)
    tekst = _KRUIS_RE.sub("✗ ", tekst)
    # In de ANS-inzage staat het label onder de optie waar het bij hoort.
    tekst = re.sub(r"(?m)^(✓ Juiste antwoord|✗ Geselecteerd antwoord)\s*$", r"\1 (= de optie hierboven)", tekst)
    tekst = re.sub(r"[ \t]+", " ", tekst)
    tekst = re.sub(r"\n\s*\n+", "\n", tekst)
    return tekst.strip()


def heeft_afbeelding(pagina) -> bool:
    try:
        return bool(pagina.get_images(full=False))
    except Exception:
        return False


def herken_pdf(pad: Path, cfg: Config, nummers: set[int] | None = None, log: Log = print) -> dict[int, str]:
    """OCR op de pagina's (1-based) in `nummers` (standaard: alle lege pagina's met een afbeelding).
    Geeft {paginanummer: tekst}; leeg als OCR niet beschikbaar is."""
    import pymupdf

    bron = tessdata(cfg, log)
    if not bron:
        return {}
    map_, taal = bron
    uit: dict[int, str] = {}
    with pymupdf.open(pad) as doc:
        for i, pagina in enumerate(doc, start=1):
            if nummers is not None and i not in nummers:
                continue
            if not heeft_afbeelding(pagina) or (nummers is None and pagina.get_text("text").strip()):
                continue
            try:
                tp = pagina.get_textpage_ocr(language=taal, dpi=DPI, full=True, tessdata=str(map_))
                tekst = _netjes(pagina.get_text("text", textpage=tp))
            except Exception as e:
                log(f"Tekstherkenning mislukt op pagina {i} van {pad.name}: {e}")
                continue
            if tekst:
                uit[i] = f"{OCR_MARKERING}\n{tekst}"
    return uit


def vul_aan(pad: Path, paginas: list[tuple[int, str, str]], cfg: Config | None,
            log: Log = print) -> tuple[list[tuple[int, str, str]], int]:
    """Vult lege PDF-pagina's aan met herkende tekst. Geeft (pagina's, aantal herkend)."""
    if cfg is None or pad.suffix.lower() != ".pdf":
        return paginas, 0
    leeg = {nr for nr, tekst, notities in paginas if not (tekst or notities).strip()}
    if not leeg:
        return paginas, 0
    herkend = herken_pdf(pad, cfg, leeg, log)
    if herkend:
        log(f"Tekstherkenning: {len(herkend)} van {len(leeg)} lege pagina's in {pad.name} gelezen.")
    return [(nr, herkend.get(nr, tekst), notities) for nr, tekst, notities in paginas], len(herkend)

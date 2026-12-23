"""Collegeopnames downloaden van videoplatforms (Kaltura, Panopto, Mediasite, YouTube, ...) met yt-dlp.

Alleen het audiospoor wordt opgehaald: voor transcriptie is beeld niet nodig, en het scheelt
ruim 90% schijfruimte. Inloggen gaat via de cookies van je browser (je bent daar al ingelogd).

Let op Chrome/Edge op Windows: die versleutelen cookies zo dat yt-dlp ze vaak niet kan lezen.
Firefox werkt wel. Alternatief: exporteer cookies.txt met een browserextensie en geef --cookies op.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from .config import Config


def download(cfg: Config, url: str, vak: str, week: int, browser: str | None = "firefox",
             cookies_bestand: str | None = None, met_beeld: bool = False,
             log: Callable[[str], None] = print) -> list[Path]:
    try:
        import yt_dlp
    except ImportError as e:
        raise RuntimeError("yt-dlp ontbreekt. Installeer met: pip install yt-dlp") from e

    from .veilig import mapnaam, onder
    doelmap = onder(cfg.inbox, mapnaam(vak), f"Week {week}" if week else "Week onbekend")
    doelmap.mkdir(parents=True, exist_ok=True)
    opties: dict = {
        "outtmpl": str(doelmap / "%(title).120B.%(ext)s"),
        "format": "bestvideo[height<=720]+bestaudio/best[height<=720]/best" if met_beeld else "bestaudio/best",
        "noplaylist": False,
        "restrictfilenames": False,
        "windowsfilenames": True,
        "quiet": True,
        "progress_hooks": [],
    }
    if cookies_bestand:
        opties["cookiefile"] = cookies_bestand
    elif browser:
        opties["cookiesfrombrowser"] = (browser,)

    bestanden: list[Path] = []

    def hook(d: dict) -> None:
        if d.get("status") == "finished":
            bestanden.append(Path(d["filename"]))
            log(f"Gedownload: {Path(d['filename']).name}")

    opties["progress_hooks"].append(hook)
    log(f"Ophalen van {url} -> {doelmap}")
    with yt_dlp.YoutubeDL(opties) as ydl:
        ydl.download([url])
    return bestanden

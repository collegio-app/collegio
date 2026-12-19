"""Instellingen en mappenstructuur.

Alle data staat in één map (standaard %USERPROFILE%\\Studiehulp, aan te passen met
de omgevingsvariabele STUDIEHULP_MAP):

    Studiehulp/
      inbox/<Vak>/<Week 3>/bestand   <- hier sleep je nieuwe bestanden in
      bestanden/<Vak>/<Week 3>/      <- verwerkte originelen
      samenvattingen/<Vak>/          <- samenvattingen als Markdown (ook buiten Claude leesbaar)
      studiehulp.db                  <- alle transcripten, slides, koppelingen, vragen
      config.toml                    <- instellingen
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

AUDIO_EXT = {".mp3", ".m4a", ".wav", ".mp4", ".mkv", ".webm", ".ogg", ".flac", ".aac", ".mov", ".wma"}
SLIDE_EXT = {".pdf", ".pptx", ".docx"}
TOETS_EXT = {".pdf", ".docx", ".pptx"}
TOETS_MAP = "Oefentoetsen"

STANDAARD_CONFIG = """\
# Instellingen voor Collegio. Na wijzigen: watcher/Claude Desktop herstarten.

[transcriptie]
# Model voor faster-whisper. "large-v3-turbo" is snel en goed en past op een RTX 3050 (4 GB).
# "large-v3" is iets nauwkeuriger maar trager en krap in 4 GB videogeheugen.
model = "large-v3-turbo"
# "cuda" = grafische kaart, "cpu" = processor (veel trager), "auto" = cuda als het kan.
apparaat = "auto"
# int8_float16 bespaart videogeheugen op de GPU; op CPU wordt automatisch int8 gebruikt.
rekenprecisie = "int8_float16"
taal = "nl"
beam_size = 5
# "auto": Collegio kiest zelf model, precisie en aantal kernen op basis van je computer (zie Instellingen > Computer).
# Zet op "uit" om precies de waarden hierboven te gebruiken.
optimaliseren = "auto"
# Stiltes overslaan (voice activity detection). Scheelt tijd en voorkomt verzonnen tekst in stiltes.
vad = true

[koppelen]
# Lengte (seconden) van de transcriptblokken die aan slides gekoppeld worden.
blok_seconden = 45

[canvas]
# Bijvoorbeeld "https://canvas.uva.nl" of "https://uu.instructure.com". Token via: studiehulp canvas login
url = "https://canvas.eur.nl"
"""

# Algemene juridische termen die Whisper anders vaak verkeerd spelt. Per vak aan te vullen.
STANDAARD_JARGON = (
    "BW, Sr, Sv, Rv, Awb, Gw, EVRM, HR, ECLI, Hoge Raad, rechtsoverweging, "
    "onrechtmatige daad, wanprestatie, toerekenbaarheid, causaal verband, relativiteit, "
    "wilsvertrouwen, Haviltex, redelijkheid en billijkheid, dwaling, rechtshandeling"
)


def data_map() -> Path:
    env = os.environ.get("STUDIEHULP_MAP")
    if env:
        return Path(env).expanduser()
    return Path.home() / "Studiehulp"


@dataclass
class Config:
    basis: Path
    model: str = "large-v3-turbo"
    apparaat: str = "auto"
    rekenprecisie: str = "int8_float16"
    taal: str = "nl"
    beam_size: int = 5
    vad: bool = True
    blok_seconden: int = 45
    canvas_url: str = ""
    extra: dict = field(default_factory=dict)

    @property
    def inbox(self) -> Path:
        return self.basis / "inbox"

    @property
    def bestanden(self) -> Path:
        return self.basis / "bestanden"

    @property
    def samenvattingen(self) -> Path:
        return self.basis / "samenvattingen"

    @property
    def db_pad(self) -> Path:
        return self.basis / "studiehulp.db"

    @property
    def config_pad(self) -> Path:
        return self.basis / "config.toml"


def zorg_voor_mappen(basis: Path | None = None) -> Path:
    basis = basis or data_map()
    for sub in ("inbox", "bestanden", "samenvattingen"):
        (basis / sub).mkdir(parents=True, exist_ok=True)
    cfg = basis / "config.toml"
    if not cfg.exists():
        cfg.write_text(STANDAARD_CONFIG, encoding="utf-8")
    return basis


def laad_config(basis: Path | None = None) -> Config:
    basis = zorg_voor_mappen(basis)
    with open(basis / "config.toml", "rb") as f:
        raw = tomllib.load(f)
    t = raw.get("transcriptie", {})
    k = raw.get("koppelen", {})
    c = raw.get("canvas", {})
    return Config(
        basis=basis,
        model=t.get("model", "large-v3-turbo"),
        apparaat=t.get("apparaat", "auto"),
        rekenprecisie=t.get("rekenprecisie", "int8_float16"),
        taal=t.get("taal", "nl"),
        beam_size=int(t.get("beam_size", 5)),
        vad=bool(t.get("vad", True)),
        blok_seconden=int(k.get("blok_seconden", 45)),
        canvas_url=str(c.get("url", "")).rstrip("/"),
        extra=raw,
    )


def zet_canvas_url(cfg: Config, url: str) -> None:
    """Past [canvas] url aan in config.toml, met behoud van de rest van het bestand."""
    import re
    url = url.strip().rstrip("/")
    if url and not url.startswith("http"):
        url = "https://" + url
    if url and not re.match(r"^https?://[\w-]+(\.[\w-]+)+(:\d+)?(/.*)?$", url):
        raise ValueError("Dat lijkt geen webadres. Vul het adres van Canvas in, bijvoorbeeld https://canvas.eur.nl")
    tekst = cfg.config_pad.read_text(encoding="utf-8")
    regel = f'url = "{url}"'
    if re.search(r"(?m)^\[canvas\]", tekst):
        deel_voor, deel_na = re.split(r"(?m)^\[canvas\]\s*$", tekst, maxsplit=1)
        if re.search(r"(?m)^url\s*=.*$", deel_na):
            deel_na = re.sub(r"(?m)^url\s*=.*$", regel, deel_na, count=1)
        else:
            deel_na = "\n" + regel + deel_na
        tekst = deel_voor + "[canvas]" + deel_na
    else:
        tekst += f"\n[canvas]\n{regel}\n"
    cfg.config_pad.write_text(tekst, encoding="utf-8")
    cfg.canvas_url = url

"""Ondertekening voor ontwikkelaarstoegang en de pluginwinkel.

De beheerder (de maker van Collegio) heeft één sleutelpaar:
  - de geheime sleutel blijft alleen op zijn eigen computer (<datamap>/beheer/geheime-sleutel.pem);
  - de openbare sleutel zit in de app (beheer_publiek.txt naast deze code).
Daarmee ondertekent hij:
  - ontwikkelaarssleutels (persoonlijk: GitHub-naam + naam + datum), die de ontwikkelaarsmodus openen;
  - de winkelindex (index.json), zodat de app weet dat de lijst en het label 'Geverifieerd' echt van hem komen.

Eerlijk: op iemands eigen computer is geen slot waterdicht. De sleutel regelt wie als bekende maker geldt en
wie publiceert; de echte bescherming is dat alleen nagelezen code het label Geverifieerd krijgt.
"""
from __future__ import annotations

import base64
import json
import time
from pathlib import Path

PUBLIEK_PAD = Path(__file__).with_name("beheer_publiek.txt")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def beschikbaar() -> bool:
    try:
        import cryptography  # noqa: F401
        return True
    except ImportError:
        return False


def publieke_sleutel() -> str | None:
    try:
        t = PUBLIEK_PAD.read_text(encoding="utf-8").strip()
        return t or None
    except OSError:
        return None


def ingericht() -> bool:
    return beschikbaar() and publieke_sleutel() is not None


# ------------------------------------------------------------------ beheerder
def maak_sleutelpaar(beheermap: Path, overschrijf: bool = False) -> str:
    """Maakt het beheerderssleutelpaar. Geeft de openbare sleutel terug en zet die in de app."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    beheermap.mkdir(parents=True, exist_ok=True)
    pad = beheermap / "geheime-sleutel.pem"
    if pad.exists() and not overschrijf:
        raise ValueError(f"Er is al een sleutel ({pad}). Een nieuwe maakt alle uitgegeven sleutels ongeldig.")
    geheim = Ed25519PrivateKey.generate()
    pad.write_bytes(geheim.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
    publiek = _b64(geheim.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))
    PUBLIEK_PAD.write_text(publiek + "\n", encoding="utf-8")
    return publiek


def _geheim(beheermap: Path):
    from cryptography.hazmat.primitives import serialization
    pad = beheermap / "geheime-sleutel.pem"
    if not pad.exists():
        raise ValueError("Geen beheerderssleutel op deze computer. Maak die eerst met: studiehulp beheer sleutelpaar")
    return serialization.load_pem_private_key(pad.read_bytes(), password=None)


def onderteken_bytes(beheermap: Path, data: bytes) -> str:
    return _b64(_geheim(beheermap).sign(data))


def maak_ontwikkelaarssleutel(beheermap: Path, github: str, naam: str, dagen: int = 365) -> str:
    gegevens = {"github": github.strip().lstrip("@"), "naam": naam.strip(), "uitgegeven": time.strftime("%Y-%m-%d"),
                "geldig_tot": time.strftime("%Y-%m-%d", time.localtime(time.time() + dagen * 86400)), "v": 1}
    inhoud = json.dumps(gegevens, ensure_ascii=False, separators=(",", ":")).encode()
    return "COLLEGIO-DEV." + _b64(inhoud) + "." + onderteken_bytes(beheermap, inhoud)


# ------------------------------------------------------------------ controle (in elke app)
def controleer_bytes(data: bytes, handtekening: str) -> bool:
    sleutel = publieke_sleutel()
    if not sleutel or not beschikbaar():
        return False
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        Ed25519PublicKey.from_public_bytes(_unb64(sleutel)).verify(_unb64(handtekening), data)
        return True
    except Exception:  # noqa: BLE001 - elke fout = ongeldig
        return False


def lees_ontwikkelaarssleutel(token: str, ingetrokken: set[str] | None = None) -> dict:
    """Geeft de gegevens van een geldige sleutel; anders ValueError met een begrijpelijke reden."""
    token = (token or "").strip()
    if not ingericht():
        raise ValueError("De ontwikkelaarsmodus is in deze versie van Collegio nog niet ingericht.")
    try:
        voor, inhoud_b64, sig = token.split(".")
        assert voor == "COLLEGIO-DEV"
        inhoud = _unb64(inhoud_b64)
    except Exception:  # noqa: BLE001
        raise ValueError("Dit is geen geldige ontwikkelaarssleutel. Kopieer hem in zijn geheel.") from None
    if not controleer_bytes(inhoud, sig):
        raise ValueError("De handtekening van deze sleutel klopt niet.")
    g = json.loads(inhoud)
    if g.get("geldig_tot", "9999") < time.strftime("%Y-%m-%d"):
        raise ValueError(f"Deze sleutel is verlopen op {g['geldig_tot']}. Vraag een nieuwe aan.")
    if ingetrokken and g.get("github", "").lower() in {x.lower() for x in ingetrokken}:
        raise ValueError("Deze sleutel is ingetrokken.")
    return g

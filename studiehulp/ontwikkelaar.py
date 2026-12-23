"""Controle van ontwikkelaarssleutels en de pluginwinkel.

De maker van Collegio heeft één sleutelpaar. De geheime sleutel staat alleen op zijn eigen computer, samen met
het beheergereedschap; geen van beide zit in de app of in de openbare code. In de app zit alleen de openbare
sleutel, als vaste waarde hieronder. Daarmee controleert Collegio:
  - ontwikkelaarssleutels (persoonlijk: GitHub-naam + naam + datum), die de ontwikkelaarsmodus openen;
  - de winkelindex (index.json), zodat de app weet dat de lijst en het label 'Geverifieerd' echt van de maker komen.

De app kan zelf niets ondertekenen en leest de vertrouwde sleutel uit geen enkel bestand: een andere sleutel
vertrouwen kan alleen met een nieuwe versie van Collegio. Een los bestand beheer_publiek.txt uit een oudere
versie wordt genegeerd.

Eerlijk: op iemands eigen computer is geen slot waterdicht; wie de code zelf aanpast, kan alles. De sleutel
regelt wie als bekende maker geldt en wie publiceert; de echte bescherming is dat alleen nagelezen code het
label Geverifieerd krijgt.
"""
from __future__ import annotations

import base64
import json
import time

# De openbare sleutel van de maker (Ed25519). Alleen een nieuwe release mag deze waarde veranderen.
VERTROUWDE_SLEUTEL = "7RrIJYfVTGLLp5Y8af-3wWeCEXq7Qa-sYqukZQk1ptQ"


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
    return VERTROUWDE_SLEUTEL or None


def ingericht() -> bool:
    return beschikbaar() and publieke_sleutel() is not None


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

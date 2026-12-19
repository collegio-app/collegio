"""Opdrachtregel: `studiehulp <opdracht>`. Zie `studiehulp --help`."""

from __future__ import annotations

import argparse
import getpass
import json
import re
import os
import shutil
import sys
from pathlib import Path

from . import db, materiaal
from .config import STANDAARD_JARGON, laad_config


def _con(cfg):
    return db.verbind(cfg.db_pad)


def cmd_init(a, cfg):
    print(f"Datamap: {cfg.basis}")
    print(f"Zet bestanden in: {cfg.inbox}\\<Vak>\\Week <n>\\")
    print(f"Instellingen: {cfg.config_pad}")


def cmd_vak(a, cfg):
    con = _con(cfg)
    if a.actie == "nieuw":
        if not a.naam:
            sys.exit('Geef een naam: studiehulp vak nieuw "Verbintenissenrecht"')
        v = db.maak_vak(con, a.naam, STANDAARD_JARGON)
        (cfg.inbox / v["naam"]).mkdir(parents=True, exist_ok=True)
        print(f"Vak '{v['naam']}' klaar. Inbox: {cfg.inbox / v['naam']}")
    else:
        print(materiaal.overzicht(con))


def cmd_verwerk(a, cfg):
    from .pipeline import verwerk_alles
    if a.ook_fouten:
        con = _con(cfg)
        n_fout = con.execute("UPDATE bronnen SET status = 'wacht', fout = NULL WHERE status = 'fout'").rowcount
        con.commit(); con.close()
        if n_fout:
            print(f"{n_fout} eerder mislukt(e) bestand(en) opnieuw in de wachtrij.")
    n = verwerk_alles(cfg)
    print(f"Klaar: {n} bestand(en) verwerkt.")


def cmd_kijk(a, cfg):
    from .pipeline import blijf_kijken
    try:
        blijf_kijken(cfg, a.interval)
    except KeyboardInterrupt:
        print("Gestopt.")


def cmd_opnieuw(a, cfg):
    con = _con(cfg)
    vak = db.vak_of_fout(con, a.vak)
    cur = con.execute("UPDATE bronnen SET status = 'wacht', fout = NULL WHERE vak_id = ? AND code = ?",
                      (vak["id"], a.code.upper()))
    con.commit()
    print("In de wachtrij gezet; draai 'studiehulp verwerk'." if cur.rowcount else "Code niet gevonden.")


def cmd_zoek(a, cfg):
    print(materiaal.zoek(_con(cfg), a.vak, " ".join(a.term)))


def cmd_bron(a, cfg):
    print(materiaal.toon_bron(_con(cfg), a.vak, " ".join(a.verwijzing)))


def cmd_test_gpu(a, cfg):
    from .transcribe import cuda_beschikbaar, laad_model
    print("CUDA beschikbaar:", cuda_beschikbaar())
    model, apparaat = laad_model(cfg)
    print(f"Model {cfg.model} geladen op {apparaat}. Alles werkt.")


def cmd_canvas(a, cfg):
    from . import canvas
    con = _con(cfg)
    if a.actie == "login":
        if not cfg.canvas_url:
            sys.exit(f"Vul eerst [canvas] url in {cfg.config_pad} in.")
        print("Maak een token aan in Canvas: Account > Instellingen > 'Nieuw toegangstoken'.")
        token = getpass.getpass("Plak je Canvas-token (je ziet niets tijdens het plakken): ").strip()
        canvas.bewaar_token(cfg.canvas_url, token)
        n = len(canvas.Canvas(cfg.canvas_url, token).vakken())
        print(f"Token werkt en is veilig opgeslagen. {n} actieve vakken gevonden.")
    elif a.actie == "vakken":
        cv = canvas.Canvas(cfg.canvas_url, canvas.haal_token(cfg.canvas_url))
        for v in cv.vakken():
            print(f"{v.get('id')}\t{v.get('course_code', '')}\t{v.get('name', '')}")
    elif a.actie == "koppel":
        print(canvas.koppel(con, a.vak, int(a.course_id)))
    elif a.actie == "sync":
        vakken = [a.vak] if a.vak else [r["naam"] for r in con.execute(
            "SELECT naam FROM vakken WHERE canvas_course_id IS NOT NULL")]
        from . import canvas_browser, panopto
        clips, plekken = {}, {}
        with canvas_browser.canvas_verbinding(cfg, cfg.canvas_url) as cv:
            for v in vakken:
                canvas.synchroniseer(cfg, con, v, cv)
                canvas.importeer_studiebronnen(cfg, con, v, cv)
                clips[v] = cv.panopto_verwijzingen(db.vak_of_fout(con, v)["canvas_course_id"])
                plekken[v] = list(getattr(cv, "onopgelost", []))
        for v, pl in plekken.items():
            bekend = {x["id"] for x in clips[v]}
            clips[v] += [x for x in canvas_browser.los_lti_op(cfg, con, cfg.canvas_url, pl) if x["id"] not in bekend]
        for v, lijst in clips.items():
            panopto.kennisclips(cfg, con, v, lijst)


def cmd_download(a, cfg):
    from .video import download
    download(cfg, a.url, a.vak, a.week, browser=None if a.cookies else a.browser,
             cookies_bestand=a.cookies, met_beeld=a.met_beeld)
    print("Draai nu 'studiehulp verwerk' (of laat de watcher het oppakken).")


def _claude_config_paden() -> list[Path]:
    paden = []
    if os.environ.get("APPDATA"):
        paden.append(Path(os.environ["APPDATA"]) / "Claude" / "claude_desktop_config.json")
    if os.environ.get("LOCALAPPDATA"):
        # Claude uit de Microsoft Store
        for p in (Path(os.environ["LOCALAPPDATA"]) / "Packages").glob("*Claude*"):
            if (p / "LocalCache").is_dir():
                paden.append(p / "LocalCache" / "Roaming" / "Claude" / "claude_desktop_config.json")
    return paden


def koppel_claude(cfg) -> list[str]:
    """Zet Studiehulp in de configuratie van Claude Desktop. Werkt ook als Claude Desktop nog nooit is
    gestart (dan bestaat de map nog niet) en voor de versie uit de Microsoft Store. Geeft meldingen terug."""
    exe = shutil.which("studiehulp-mcp") or str(Path(sys.executable).with_name("studiehulp-mcp.exe"))
    if not Path(exe).exists():
        return [f"{exe} bestaat niet: draai eerst Installeren.bat of Bijwerken.bat."]
    item = {"command": exe, "args": [], "env": {"STUDIEHULP_MAP": str(cfg.basis)}}
    alle = _claude_config_paden()
    # Versie uit de Microsoft Store: altijd in de eigen pakketmap schrijven (die leest de Store-app), ook als
    # Claude daar nog niets heeft aangemaakt. Gewone installatie: %APPDATA%/Claude.
    kandidaten = [p for p in alle if "Packages" in p.parts]
    kandidaten += [p for p in alle if "Packages" not in p.parts and (p.parent.exists() or not kandidaten)]
    uit = []
    for pad in kandidaten:
        pad.parent.mkdir(parents=True, exist_ok=True)
        data = {}
        if pad.exists():
            shutil.copy2(pad, pad.with_suffix(".json.bak"))
            try:
                data = json.loads(pad.read_text(encoding="utf-8-sig") or "{}")
            except ValueError:
                uit.append(f"{pad} was geen geldige JSON; reservekopie staat in .json.bak, bestand opnieuw aangemaakt.")
                data = {}
        data.setdefault("mcpServers", {})["studiehulp"] = item
        pad.write_text(json.dumps(data, indent=2), encoding="utf-8")
        uit.append(f"Toegevoegd aan {pad}.")
    if not kandidaten:
        uit.append("Geen plek voor de Claude Desktop-configuratie gevonden. Is Claude Desktop geïnstalleerd?")
    return uit


def claude_status(cfg) -> dict:
    gevonden = []
    for pad in _claude_config_paden():
        try:
            data = json.loads(pad.read_text(encoding="utf-8-sig"))
            if "studiehulp" in (data.get("mcpServers") or {}):
                gevonden.append(str(pad))
        except (OSError, ValueError):
            pass
    laatste = ""
    for pad in _claude_config_paden():
        try:
            regels = (pad.parent / "logs" / "mcp-server-studiehulp.log").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        laatste = "\n".join(r for r in regels[-200:] if re.search(r"error|fout|exception|traceback", r, re.I))[-1200:]
        break
    return {"gekoppeld": bool(gevonden), "paden": gevonden, "fouten": laatste}


def cmd_claude(a, cfg):
    for regel in koppel_claude(cfg):
        print(regel)
    print("Sluit Claude Desktop helemaal af (ook via het pictogram rechtsonder bij de klok) en start het opnieuw.")


def cmd_snelkoppeling(a, cfg):
    """Maakt 'Collegio' op het bureaublad en in het Startmenu (Windows)."""
    if sys.platform != "win32":
        sys.exit("Alleen op Windows.")
    doel = Path(sys.executable).with_name("Collegio.exe")
    if not doel.exists():
        doel = Path(sys.executable).with_name("studiehulp-app.exe")
    if not doel.exists():
        sys.exit(f"{doel} niet gevonden; draai eerst Bijwerken.bat.")
    ps = (
        "$s = New-Object -ComObject WScript.Shell;"
        "foreach ($map in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {"
        "  Remove-Item -LiteralPath (Join-Path $map 'Studiehulp.lnk') -ErrorAction SilentlyContinue;"
        "  $l = $s.CreateShortcut((Join-Path $map 'Collegio.lnk'));"
        f"  $l.TargetPath = '{doel}'; $l.WorkingDirectory = '{doel.parent.parent.parent}';"
        f"  $l.IconLocation = '{Path(__file__).parent / 'static' / 'logo.ico'},0';"
        "  $l.Description = 'Collegio: colleges, samenvattingen en planning'; $l.Save() };"
        # Vastgemaakt aan de taakbalk: dezelfde snelkoppeling een nieuw icoon geven
        "$tb = Join-Path $env:APPDATA 'Microsoft\\Internet Explorer\\Quick Launch\\User Pinned\\TaskBar';"
        "if (Test-Path $tb) { Get-ChildItem $tb -Filter *.lnk | ForEach-Object { $k = $s.CreateShortcut($_.FullName);"
        f"  if ($k.TargetPath -like '*studiehulp-app.exe' -or $k.TargetPath -like '*Collegio.exe') {{ $k.TargetPath = '{doel}'; $k.IconLocation = '{Path(__file__).parent / 'static' / 'logo.ico'},0'; $k.Save() }} }} }};"
        "Start-Process -WindowStyle Hidden ie4uinit.exe -ArgumentList '-show'"
    )
    import subprocess
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True)
    print("Snelkoppeling 'Collegio' staat op je bureaublad en in het Startmenu.")


def cmd_beheer(a, cfg):
    """Alleen voor de beheerder: sleutelpaar, ontwikkelaarssleutels en de winkelindex ondertekenen."""
    from . import ontwikkelaar
    beheermap = cfg.basis / "beheer"
    if a.actie == "sleutelpaar":
        publiek = ontwikkelaar.maak_sleutelpaar(beheermap, overschrijf=a.overschrijf)
        print("Sleutelpaar gemaakt.")
        print(f"  Geheime sleutel (NOOIT delen, maak een back-up): {beheermap / 'geheime-sleutel.pem'}")
        print(f"  Openbare sleutel (staat nu in de app): {publiek}")
    elif a.actie == "goedkeuren":
        if not a.github or not a.naam:
            sys.exit('Gebruik: studiehulp beheer goedkeuren --github NAAM --naam "Volledige naam"')
        print(ontwikkelaar.maak_ontwikkelaarssleutel(beheermap, a.github, a.naam, a.dagen))
    elif a.actie == "index":
        pad = Path(a.bestand or "index.json")
        sig = ontwikkelaar.onderteken_bytes(beheermap, pad.read_bytes())
        pad.with_name(pad.name + ".sig").write_text(sig + "\n", encoding="utf-8")
        print(f"Ondertekend: {pad.name}.sig. Zet beide bestanden in de winkel-repo.")
    elif a.actie == "controleer":
        from . import plugins
        p = Path(a.bestand or ".")
        man, fouten, waarsch = plugins.controleer(p)
        print(f"{man.get('id', p.name)} {man.get('versie', '')}")
        for f in fouten:
            print("  FOUT:", f)
        for w in waarsch:
            print("  let op:", w)
        if not fouten:
            print("  In orde.")
        sys.exit(1 if fouten else 0)


def cmd_app(a, cfg):
    from .app import main as app_main
    app_main()


def main(argv=None):
    p = argparse.ArgumentParser(prog="studiehulp", description="Hoorcolleges en slides verwerken tot studiemateriaal.")
    sub = p.add_subparsers(dest="opdracht", required=True)

    sub.add_parser("init", help="Mappen en instellingen aanmaken").set_defaults(f=cmd_init)
    s = sub.add_parser("vak", help="Vakken beheren")
    s.add_argument("actie", choices=["nieuw", "lijst"])
    s.add_argument("naam", nargs="?")
    s.set_defaults(f=cmd_vak)
    s = sub.add_parser("verwerk", help="Inbox één keer verwerken")
    s.add_argument("--ook-fouten", action="store_true", help="eerder mislukte bestanden opnieuw proberen")
    s.set_defaults(f=cmd_verwerk)
    s = sub.add_parser("kijk", help="Inbox blijven verwerken (watcher)")
    s.add_argument("--interval", type=int, default=30)
    s.set_defaults(f=cmd_kijk)
    s = sub.add_parser("opnieuw", help="Een bron opnieuw verwerken, bijv. na jargon toevoegen")
    s.add_argument("vak"); s.add_argument("code")
    s.set_defaults(f=cmd_opnieuw)
    s = sub.add_parser("zoek", help="Zoeken in een vak")
    s.add_argument("vak"); s.add_argument("term", nargs="+")
    s.set_defaults(f=cmd_zoek)
    s = sub.add_parser("bron", help="Tekst achter een verwijzing tonen, bijv. W3-A1 47:12")
    s.add_argument("vak"); s.add_argument("verwijzing", nargs="+")
    s.set_defaults(f=cmd_bron)
    sub.add_parser("test-gpu", help="Controleren of transcriptie op de GPU werkt").set_defaults(f=cmd_test_gpu)
    s = sub.add_parser("canvas", help="Canvas: login | vakken | koppel <vak> <id> | sync [vak]")
    s.add_argument("actie", choices=["login", "vakken", "koppel", "sync"])
    s.add_argument("vak", nargs="?"); s.add_argument("course_id", nargs="?")
    s.set_defaults(f=cmd_canvas)
    s = sub.add_parser("download", help="Collegeopname downloaden (alleen audio) naar de inbox")
    s.add_argument("url"); s.add_argument("vak"); s.add_argument("week", type=int)
    s.add_argument("--browser", default="firefox", help="browser waarvan de inlogcookies gebruikt worden")
    s.add_argument("--cookies", help="pad naar geëxporteerd cookies.txt (alternatief voor --browser)")
    s.add_argument("--met-beeld", action="store_true", help="ook beeld downloaden (720p)")
    s.set_defaults(f=cmd_download)
    sub.add_parser("claude", help="Studiehulp toevoegen aan Claude Desktop").set_defaults(f=cmd_claude)
    sub.add_parser("snelkoppeling", help="Bureaubladpictogram maken (Windows)").set_defaults(f=cmd_snelkoppeling)
    sub.add_parser("app", help="De Collegio-app openen").set_defaults(f=cmd_app)
    s = sub.add_parser("beheer", help="Beheerder: sleutelpaar | goedkeuren | index | controleer")
    s.add_argument("actie", choices=["sleutelpaar", "goedkeuren", "index", "controleer"])
    s.add_argument("--github"); s.add_argument("--naam"); s.add_argument("--dagen", type=int, default=365)
    s.add_argument("--bestand"); s.add_argument("--overschrijf", action="store_true")
    s.set_defaults(f=cmd_beheer)

    a = p.parse_args(argv)
    cfg = laad_config()
    a.f(a, cfg)


if __name__ == "__main__":
    main()

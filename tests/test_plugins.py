"""Tests voor het plugin-systeem en de ontwikkelaarssleutels. Draaien: python tests/test_plugins.py"""
import io
import json
import os
import sys
import tempfile
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
TMP = Path(tempfile.mkdtemp())
os.environ["STUDIEHULP_MAP"] = str(TMP / "data")

from studiehulp import config, db, ontwikkelaar, plugins as P  # noqa: E402

cfg = config.laad_config()
con = db.verbind(cfg.db_pad)
basis = cfg.basis


def maak(map_: Path, manifest: dict, bestanden: dict | None = None) -> Path:
    map_.mkdir(parents=True, exist_ok=True)
    (map_ / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    for naam, inhoud in (bestanden or {}).items():
        (map_ / naam).write_text(inhoud, encoding="utf-8")
    return map_


BASIS = {"naam": "Test", "versie": "1.0.0", "beschrijving": "Een test.", "maker": {"naam": "Tester", "github": "tester"},
         "collegio": ">=1.0", "rechten": [], "privacy": {"stuurt_naar": []}}

# --- controle
thema = maak(TMP / "bron" / "thema", {**BASIS, "id": "tester.donker", "soort": "thema",
                                     "thema": {"kleuren": {"accent": "#112233", "bg": "#000"}, "donker": True, "css": "t.css"}},
             {"t.css": "body { letter-spacing: .1px; } .x { background: url(./bg.png); }"})
m, fouten, _ = P.controleer(thema)
assert not fouten, fouten
slecht = maak(TMP / "bron" / "slecht", {**BASIS, "id": "Fout ID", "soort": "thema", "versie": "1",
                                       "thema": {"kleuren": {"onzin": "rood"}, "css": "t.css"}},
              {"t.css": "@import url(https://evil.example/x.css);"})
_, fouten, _ = P.controleer(slecht)
assert any("id" in f for f in fouten) and any("versie" in f for f in fouten) and any("themakleur" in f.lower() for f in fouten) \
    and any("@import" in f for f in fouten), fouten
_, fouten, _ = P.controleer(maak(TMP / "bron" / "lek", {**BASIS, "id": "tester.lek", "soort": "uitbreiding",
                                                       "privacy": {"stuurt_naar": [], "transcripten": True}}))
assert any("transcripten" in f for f in fouten), fouten
_, fouten, _ = P.controleer(maak(TMP / "bron" / "net", {**BASIS, "id": "tester.net", "soort": "uitbreiding", "rechten": ["netwerk"]}))
assert any("stuurt_naar" in f for f in fouten), fouten
print("Controle: ok")

# --- installeren, thema, terugzetten, verwijderen
man = P.installeer_pakket(con, basis, P.pak_in(thema))
assert man["id"] == "tester.donker"
css = P.thema_css(con, basis)
assert "--accent: #112233" in css and "color-scheme: dark" in css and "url(/plugin-bestand/tester.donker/bg.png)" in css, css
(thema / "plugin.json").write_text(json.dumps({**json.loads((thema / "plugin.json").read_text()), "versie": "1.1.0"}))
P.installeer_pakket(con, basis, P.pak_in(thema))
assert P.staat(con)["tester.donker"]["versie"] == "1.1.0"
assert P.zet_terug(con, basis, "tester.donker")["versie"] == "1.0.0"
P.zet_aan(con, basis, "tester.donker", False)
assert "geen thema" in P.thema_css(con, basis)
print("Installeren en thema: ok")

# zip met pad naar buiten wordt geweigerd
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("plugin.json", json.dumps({**BASIS, "id": "tester.boos", "soort": "uitbreiding"}))
    z.writestr("../../buiten.txt", "x")
try:
    P.installeer_pakket(con, basis, buf.getvalue())
    raise AssertionError("pad buiten de plugin had geweigerd moeten worden")
except P.PluginFout as e:
    assert "Ongeldig pad" in str(e)
assert not (basis / "buiten.txt").exists()
# pakket met een bovenmap (zoals een GitHub-download) mag wel
buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("stijl-main/plugin.json", json.dumps({**BASIS, "id": "tester.stijl", "soort": "uitbreiding",
                                                    "sjablonen": [{"naam": "Kort", "tekst": "Schrijf kort."}],
                                                    "rechten": ["meldingen"],
                                                    "meldingen": [{"bij": "college_binnen", "tekst": "{vak}: {titel} binnen"},
                                                                  {"bij": "college_binnen", "als": {"vak": "Iets anders"}, "tekst": "niet"}],
                                                    "instellingen": [{"sleutel": "adres", "type": "url", "label": "Adres"},
                                                                     {"sleutel": "hoe", "type": "keuze", "label": "Hoe", "opties": ["a", "b"]}]}))
P.installeer_pakket(con, basis, buf.getvalue())
assert [s["naam"] for s in P.sjablonen(con, basis)] == ["Kort"]
meldingen = []
P.gebeurtenis("college_binnen", con, basis, meldingen.append, vak="Strafrecht", titel="College 6")
assert meldingen == ["Strafrecht: College 6 binnen"], meldingen
assert P.zet_instellingen(con, basis, "tester.stijl", {"adres": "https://moodle.uva.nl", "hoe": "b"}) == {"adres": "https://moodle.uva.nl", "hoe": "b"}
for fout in ({"adres": "geen-url"}, {"hoe": "c"}):
    try:
        P.zet_instellingen(con, basis, "tester.stijl", fout)
        raise AssertionError(fout)
    except P.PluginFout:
        pass
# noodrem: geblokkeerde plugin gaat uit en kan niet meer aan
assert P.pas_blokkades_toe(con, basis, ["tester.stijl@1.0.0"]) == ["Test"]
assert P.staat(con)["tester.stijl"]["aan"] is False
try:
    P.zet_aan(con, basis, "tester.stijl", True)
    raise AssertionError("geblokkeerde plugin mocht weer aan")
except P.PluginFout:
    pass
assert P.pas_blokkades_toe(con, basis, ["tester.stijl"]) == []   # al uitgezet: geen dubbele melding
assert P.is_geblokkeerd("a.b", "2.0.0", ["a.b@1.0.0"]) is False and P.is_geblokkeerd("a.b", "1.0.0", ["a.b"]) is True
s_ = P.staat(con); s_["tester.stijl"].update(geblokkeerd=False, aan=True); P.zet_staat(con, s_)
print("Sjablonen, meldingen, instellingen en noodrem: ok")

# --- plugin-versie 1.1: instellingen die iets doen, kaarten en panelen
rijk = maak(TMP / "bron" / "rijk", {**BASIS, "id": "tester.rijk", "soort": "uitbreiding", "collegio": ">=1.1", "rechten": ["meldingen"],
    "instellingen": [
        {"sleutel": "kleur", "type": "kleur", "label": "Kleur", "standaard": "#123456", "css_var": "accent"},
        {"sleutel": "rond", "type": "bereik", "label": "Rond", "min": 0, "max": 20, "standaard": 8, "css_var": "r"},
        {"sleutel": "compact", "type": "schakelaar", "label": "Compact", "standaard": False, "css": ".regel { padding: 4px; }"},
        {"sleutel": "dicht", "type": "keuze", "label": "Dicht", "standaard": "a", "opties": [{"waarde": "a"}, {"waarde": "b", "css": ".x { gap: 1px; }"}]},
        {"sleutel": "woorden", "type": "bereik", "label": "Woorden", "min": 50, "max": 200, "standaard": 100},
        {"sleutel": "aan", "type": "schakelaar", "label": "Aan", "standaard": True}],
    "sjablonen": [{"naam": "S", "tekst": "Max {{woorden}} woorden.", "als": "aan"}],
    "meldingen": [{"bij": "dagstart", "tekst": "Hoi", "als_instelling": "aan"}],
    "kaarten": [{"titel": "Vandaag", "tekst": "{{vandaag.open}} open, {{woorden}} woorden", "knop": {"tekst": "Open", "naar": "paneel:p"}}],
    "panelen": [{"id": "p", "titel": "Paneel", "bestand": "p.html", "plek": "menu"}]},
    {"p.html": "<!DOCTYPE html><p>hoi</p>", "p.js": "console.log(1)"})
assert P.controleer(rijk)[1] == [], P.controleer(rijk)[1]
P.installeer_pakket(con, basis, P.pak_in(rijk))
css = P.thema_css(con, basis)
assert "--accent: #123456" in css and "--r: 8px" in css and ".regel" not in css, css
P.zet_instellingen(con, basis, "tester.rijk", {"compact": True, "dicht": "b", "rond": 12})
css = P.thema_css(con, basis)
assert ".regel { padding: 4px; }" in css and ".x { gap: 1px; }" in css and "--r: 12px" in css, css
for fout in ({"kleur": "rood"}, {"rond": 99}, {"dicht": "c"}):
    try:
        P.zet_instellingen(con, basis, "tester.rijk", fout); raise AssertionError(fout)
    except P.PluginFout:
        pass
assert any(s_["tekst"] == "Max 100 woorden." for s_ in P.sjablonen(con, basis))
k = [x for x in P.kaarten(con, basis) if x["id"] == "tester.rijk"][0]
assert k["tekst"] == "{{vandaag.open}} open, 100 woorden" and k["knop"]["naar"] == "paneel:tester.rijk/p", k
assert [x["id"] for x in P.panelen(con, basis) if x["plugin"] == "tester.rijk"] == ["p"]
assert P.plugin_bestand(basis, "tester.rijk", "p.html") is None and P.plugin_bestand(basis, "tester.rijk", "p.js")
P.zet_instellingen(con, basis, "tester.rijk", {"aan": False})
assert not any(s_["naam"] == "S" for s_ in P.sjablonen(con, basis))
meld = []; P.gebeurtenis("dagstart", con, basis, meld.append)
assert "Hoi" not in meld, meld
# te ver: css met een adres van buiten, html zonder paneel, onbekende variabele
_, f, _ = P.controleer(maak(TMP / "bron" / "boos2", {**BASIS, "id": "tester.boos2", "soort": "uitbreiding",
    "instellingen": [{"sleutel": "a", "type": "schakelaar", "label": "A", "css": "body{background:url(https://x.nl/p.png)}"},
                     {"sleutel": "b", "type": "kleur", "label": "B", "css_var": "body"}]}, {"x.html": "<p>", "y.js": ""}))
assert any("adressen" in x for x in f) and any("css_var" in x for x in f) and any(".html" in x for x in f), f
print("Plugin-versie 1.1 (instellingen, kaarten, panelen): ok")

# --- code-plugins
code = maak(TMP / "bron" / "code", {**BASIS, "id": "tester.code", "soort": "uitbreiding", "code": "plugin.py",
                                   "rechten": ["meldingen", "claude"]},
            {"plugin.py": "def registreer(c):\n    c.bij('taak_afgevinkt', lambda d: c.melding('klaar: ' + d['titel']))\n"
                          "    @c.claude_tool\n    def hallo(naam: str) -> str:\n        '''Zegt hallo.'''\n        return 'hallo ' + naam\n"})
try:
    P.installeer_pakket(con, basis, P.pak_in(code))
    raise AssertionError("code-plugin zonder verificatie had geweigerd moeten worden")
except P.PluginFout as e:
    assert "Geverifieerd" in str(e)
P.installeer_pakket(con, basis, P.pak_in(code), mag_code=True)
geladen = P.laad_code(con, basis, ontwikkelaar=False, meld=print)
assert "tester.code" not in geladen and "niet geverifieerd" in P.LAADFOUTEN.get("tester.code", ""), (geladen, P.LAADFOUTEN)
# als eigen plugin in de ontwikkelmap laadt hij wel (in de ontwikkelaarsmodus)
import shutil  # noqa: E402
shutil.copytree(code, P.mappen(basis)["ontwikkel"] / "tester.code")
meldingen = []
assert "tester.code" in P.laad_code(con, basis, ontwikkelaar=True, meld=meldingen.append)
assert [f.__name__ for _, f in P.CLAUDE_TOOLS] == ["hallo"]
P.gebeurtenis("taak_afgevinkt", con, basis, meldingen.append, ontwikkelaar=True, titel="Belinfante h8")
time.sleep(0.3)
assert "klaar: Belinfante h8" in meldingen, meldingen
# veilige modus na een vastloper
(P.mappen(basis)["plugins"] / ".laden-app").write_text("x")
assert P.laad_code(con, basis, True, print) == ["veilige_modus"] and P.veilige_modus_actief("app")
print("Code-plugins en veilige modus: ok")

# --- ontwikkelen en publiceren
p = P.nieuwe(basis, "tester.nieuw", "Nieuw", "code", "Tester")
assert P.controleer(p)[1] == [], P.controleer(p)[1]
r = P.publiceer(basis, "tester.nieuw", "minor")
assert r["entry"]["versie"] == "0.2.0" and len(r["entry"]["sha256"]) == 64 and Path(r["pakket"]).exists()
try:
    P.ontwikkel_pad(basis, "tester.nieuw", "../../config.toml")
    raise AssertionError("pad buiten de plugin")
except P.PluginFout:
    pass
print("Ontwikkelen en publiceren: ok")

# --- indeling (1.2): dashboard en menu aanpassen, omkeerbaar
ind = maak(TMP / "bron" / "indeling", {**BASIS, "id": "tester.rustig", "soort": "uitbreiding", "collegio": ">=1.2",
    "instellingen": [{"sleutel": "aan", "type": "schakelaar", "label": "Aan", "standaard": True}],
    "panelen": [{"id": "week", "titel": "Week", "bestand": "w.html", "plek": "dashboard", "hoogte": 150}],
    "indeling": {"als": "aan", "dashboard": {"kolommen": 1, "volgorde": ["paneel:week", "vandaag"], "zone": {"paneel:week": "boven"},
                 "verberg": ["nieuw"]}, "menu": {"volgorde": ["leren", "dashboard"], "verberg": ["vakken"]}}},
    {"w.html": "<p>week</p>"})
assert P.controleer(ind)[1] == [], P.controleer(ind)[1]
P.installeer_pakket(con, basis, P.pak_in(ind))
i = P.indeling(con, basis)
assert i["dashboard"]["kolommen"] == 1 and "nieuw" in i["dashboard"]["verberg"] and i["menu"]["verberg"] == ["vakken"]
assert i["dashboard"]["volgorde"][0] == "paneel:tester.rustig/week" and i["panelen"][0]["hoogte"] == 150
P.zet_instellingen(con, basis, "tester.rustig", {"aan": False})
i = P.indeling(con, basis)
assert i["dashboard"]["verberg"] == [] and i["menu"]["volgorde"] == [] and len(i["panelen"]) == 1, i   # paneel blijft, indeling niet
P.zet_aan(con, basis, "tester.rustig", False)
assert P.indeling(con, basis)["panelen"] == []
for fout_ind, woord in (({"dashboard": {"verberg": ["aandacht"]}}, "aandacht"), ({"menu": {"verberg": ["plugins"]}}, "Plugins"),
                        ({"dashboard": {"zone": {"vandaag": "links"}}}, "zone"), ({"dashboard": {"volgorde": ["paneel:onbekend"]}}, "volgorde"),
                        ({"als": "bestaat-niet"}, "schakelaar"), ({"scripts": 1}, "alleen")):
    m_ = json.loads((ind / "plugin.json").read_text(encoding="utf-8")); m_["indeling"] = fout_ind
    (ind / "plugin.json").write_text(json.dumps(m_), encoding="utf-8")
    assert any(woord in f for f in P.controleer(ind)[1]), (fout_ind, P.controleer(ind)[1])
print("Indeling: ok")

# --- koppeling met Claude: uit en alleen lezen
from studiehulp import mcp_server as M  # noqa: E402
import asyncio  # noqa: E402


async def roep(naam, args):
    try:
        await M.mcp.call_tool(naam, args)
        return "ok"
    except Exception as e:  # noqa: BLE001
        return str(e)

for stand, lezen, schrijven in (("aan", "ok", "ok"), ("lezen", "ok", "alleen lezen"), ("uit", "staat uit", "staat uit")):
    con.execute("INSERT OR REPLACE INTO meta (sleutel, waarde) VALUES ('claude_koppeling', ?)", (stand,)); con.commit()
    assert lezen in asyncio.run(roep("overzicht", {})), stand
    assert schrijven in asyncio.run(roep("sla_planning_op", {"taken": []})), stand
con.execute("DELETE FROM meta WHERE sleutel = 'claude_koppeling'"); con.commit()
print("Koppeling met Claude: ok")

# --- sleutels (met een tijdelijke openbare sleutel, zodat de echte niet wordt aangeraakt)
if ontwikkelaar.beschikbaar():
    # De app kan zelf niets ondertekenen en vertrouwt alleen de sleutel in de code; geen bestand kan dat veranderen.
    assert not any(hasattr(ontwikkelaar, f) for f in ("maak_sleutelpaar", "onderteken_bytes", "maak_ontwikkelaarssleutel"))
    from studiehulp import cli
    assert not hasattr(cli, "cmd_beheer")
    echt = ontwikkelaar.VERTROUWDE_SLEUTEL
    vals = Path(ontwikkelaar.__file__).with_name("beheer_publiek.txt")
    oud_bestand = vals.read_bytes() if vals.exists() else None
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    _test_geheim = Ed25519PrivateKey.generate()
    test_publiek = ontwikkelaar._b64(_test_geheim.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))

    def onderteken(data):
        return ontwikkelaar._b64(_test_geheim.sign(data))

    def maak_token(github, naam, dagen=365):
        inhoud = json.dumps({"github": github.strip().lstrip("@"), "naam": naam, "uitgegeven": time.strftime("%Y-%m-%d"),
                             "geldig_tot": time.strftime("%Y-%m-%d", time.localtime(time.time() + dagen * 86400)), "v": 1},
                            separators=(",", ":")).encode()
        return "COLLEGIO-DEV." + ontwikkelaar._b64(inhoud) + "." + onderteken(inhoud)

    token = maak_token("@jan", "Jan Jansen")
    try:                                                     # een oud sleutelbestand met een eigen sleutel: genegeerd
        vals.write_text(test_publiek + "\n", encoding="utf-8")
        assert ontwikkelaar.publieke_sleutel() == echt
        try:
            ontwikkelaar.lees_ontwikkelaarssleutel(token)
            raise AssertionError("zelfgemaakte sleutel geaccepteerd")
        except ValueError as e:
            assert "handtekening" in str(e), e
        assert not ontwikkelaar.controleer_bytes(b"x", onderteken(b"x"))
    finally:
        vals.unlink() if oud_bestand is None else vals.write_bytes(oud_bestand)
    print("Vertrouwde sleutel vast in de code: ok")
    ontwikkelaar.VERTROUWDE_SLEUTEL = test_publiek           # alleen binnen deze test
    assert ontwikkelaar.lees_ontwikkelaarssleutel(token)["github"] == "jan"
    kapot = token[:-3] + ("AAA" if not token.endswith("AAA") else "BBB")
    for t, verwacht in ((kapot, "handtekening"), ("onzin", "geen geldige"), (token, "ingetrokken")):
        try:
            ontwikkelaar.lees_ontwikkelaarssleutel(t, {"jan"} if verwacht == "ingetrokken" else None)
            raise AssertionError(verwacht)
        except ValueError as e:
            assert verwacht in str(e), (verwacht, e)
    data = b'{"plugins": []}'
    assert ontwikkelaar.controleer_bytes(data, onderteken(data))
    assert not ontwikkelaar.controleer_bytes(data + b" ", onderteken(data))
    print("Ontwikkelaarssleutels: ok")

    # --- plugin-tools voor Claude: alleen met een geldige sleutel, bij elke aanroep gecontroleerd
    def zet_sleutel(t):
        con.execute("DELETE FROM meta WHERE sleutel = 'ontwikkelaar_sleutel'")
        if t:
            con.execute("INSERT INTO meta (sleutel, waarde) VALUES ('ontwikkelaar_sleutel', ?)", (t,))
        con.commit()

    def zichtbaar():
        return {t.name for t in asyncio.run(M.mcp.list_tools())} & M.ONTWIKKEL_TOOLS

    zet_sleutel(token)
    M._registreer_extra()                                     # de server start terwijl de modus aan staat
    assert zichtbaar() == M.ONTWIKKEL_TOOLS, zichtbaar()
    assert asyncio.run(roep("plugin_lijst", {})) == "ok"
    schrijf = {"id": "tester.nieuw", "bestand": "geheim.md", "inhoud": "x"}
    doel = P.ontwikkel_pad(basis, "tester.nieuw", "geheim.md")
    verlopen = maak_token("jan", "Jan Jansen", dagen=-2)
    for t in (None, verlopen, kapot):                         # daarna uitgezet, verlopen of ongeldig: meteen dicht
        zet_sleutel(t)
        assert zichtbaar() == set(), zichtbaar()
        for naam in M.ONTWIKKEL_TOOLS:
            assert "ontwikkelaarstoegang" in asyncio.run(roep(naam, schrijf)), naam
        assert not doel.exists()
        assert asyncio.run(roep("overzicht", {})) == "ok"
    zet_sleutel(token)
    assert asyncio.run(roep("plugin_schrijf", schrijf)) == "ok" and doel.exists()
    doel.unlink()

    # ingetrokken via de winkelindex: geldt meteen voor Claude, en alleen met een geldige handtekening
    import requests
    from types import SimpleNamespace as Antwoord
    echte_get = requests.get

    def zet_winkel(namen, geldig=True):
        ruw = json.dumps({"plugins": [], "ingetrokken": namen}).encode()
        sig = onderteken(ruw if geldig else b"anders")
        requests.get = lambda url, timeout=0: Antwoord(status_code=200, ok=True, content=ruw, text=sig, raise_for_status=lambda: None)
        P.winkel(cfg, vers=True)

    try:
        zet_winkel(["jan"], geldig=False)
        assert P.ingetrokken_sleutels(con) == set() and M.ontwikkelaar_aan()
        zet_winkel(["Jan"])
        assert zichtbaar() == set() and "ontwikkelaarstoegang" in asyncio.run(roep("plugin_lijst", {}))
        zet_winkel([], geldig=False)                          # vervalste index heft een intrekking niet op
        P._WINKEL_CACHE.clear()                               # en een herstart ook niet
        assert not M.ontwikkelaar_aan()
        zet_winkel([])
        assert M.ontwikkelaar_aan()
    finally:
        requests.get = echte_get
        P._WINKEL_CACHE.clear()
    zet_sleutel(None)
    print("Plugin-tools zonder ontwikkelaarstoegang: ok")

# --- 1.3: eigen opslag, vrije indeling en talen (met de echte winkelplugins als ze er zijn)
P.bewaar_opslag(basis, "tester.opslag", "a", {"x": 1})
assert P.lees_opslag(basis, "tester.opslag") == {"a": {"x": 1}}
P.bewaar_opslag(basis, "tester.opslag", "a", None)
assert P.lees_opslag(basis, "tester.opslag") == {}
try:
    P.bewaar_opslag(basis, "tester.opslag", "groot", "x" * (P.OPSLAG_MAX + 10))
    raise AssertionError("opslag te groot")
except P.PluginFout:
    pass
try:
    P.lees_opslag(basis, "../ontsnap")
    raise AssertionError("pad")
except P.PluginFout:
    pass

vrij = maak(TMP / "bron" / "vrij", {**BASIS, "id": "tester.vrij", "soort": "uitbreiding", "collegio": ">=1.3",
                                   "rechten": ["indeling"], "indeling": {"vrij": True}})
assert not P.controleer(vrij)[1]
zonder = maak(TMP / "bron" / "vrij2", {**BASIS, "id": "tester.vrij2", "soort": "uitbreiding", "collegio": ">=1.3",
                                      "indeling": {"vrij": True}})
assert P.controleer(zonder)[1], "vrije indeling zonder recht moet fout zijn"
P.installeer_pakket(con, basis, P.pak_in(vrij))
P.zet_aan(con, basis, "tester.vrij", True)
P.zet_vrije_indeling(con, basis, "tester.vrij", {"menu": {"volgorde": ["planning", "leren"]}})
assert P.indeling(con, basis)["menu"]["volgorde"][:2] == ["planning", "leren"], P.indeling(con, basis)
P.verwijder(con, basis, "tester.vrij")
# 1.4: vrij raster, zijbalk en bovenbalk
goed = {"dashboard": {"raster": True, "breedte": {"vandaag": 7, "paneel:x.y/z": 5}, "hoogte": {"paneel:x.y/z": 300}, "afstand": 12,
                      "paginabreedte": "breed", "verberg": ["kop"]},
        "menu": {"volgorde": ["vakken", "dashboard", "instellingen"], "verberg": ["merk", "panelen", "toevoegen"], "panelen": "lijst", "vakken": "compact"},
        "zijbalk": {"kant": "rechts", "breedte": 220, "ingeklapt": True}, "bovenbalk": {"zoeken": "midden"}}
assert not P._controleer_indeling(goed, set(), set()), P._controleer_indeling(goed, set(), set())
for fout in ({"dashboard": {"breedte": {"vandaag": 13}}}, {"dashboard": {"verberg": ["aandacht"]}}, {"menu": {"verberg": ["plugins"]}},
             {"zijbalk": {"breedte": 900}}, {"bovenbalk": {"zoeken": "onder"}}, {"dashboard": {"paginabreedte": "reus"}}, {"kleur": 1}):
    assert P._controleer_indeling(fout, set(), set()), fout
P.installeer_pakket(con, basis, P.pak_in(vrij))
P.zet_aan(con, basis, "tester.vrij", True)
P.zet_vrije_indeling(con, basis, "tester.vrij", goed)
I = P.indeling(con, basis)
assert I["zijbalk"] == {"kant": "rechts", "breedte": 220, "ingeklapt": True} and I["bovenbalk"]["zoeken"] == "midden"
assert I["dashboard"]["raster"] and I["dashboard"]["breedte"]["vandaag"] == 7 and I["menu"]["panelen"] == "lijst", I
P.verwijder(con, basis, "tester.vrij")
assert P.indeling(con, basis)["menu"]["panelen"] == "pictogrammen" and not P.indeling(con, basis)["dashboard"]["raster"]
print("Opslag en vrije indeling: ok")

taal = maak(TMP / "bron" / "taal", {**BASIS, "id": "tester.taal", "soort": "uitbreiding", "collegio": ">=1.3",
                                   "instellingen": [{"sleutel": "taal", "type": "keuze", "label": "Taal", "standaard": "nl",
                                                     "opties": ["nl", "en", "ar"]},
                                                    {"sleutel": "terugval", "type": "keuze", "label": "T", "standaard": "en",
                                                     "opties": ["en", "nl"]},
                                                    {"sleutel": "samenvatting", "type": "keuze", "label": "S", "standaard": "app",
                                                     "opties": ["app", "nl", "en", "ar"]}],
                                   "talen": [{"code": "en", "naam": "English", "bestand": "en.json"},
                                             {"code": "ar", "naam": "Arabisch", "bestand": "ar.json", "richting": "rtl"}]},
            {"en.json": json.dumps({"Opslaan": "Save", "Sluiten": "Close"}),
             "ar.json": json.dumps({"Opslaan": "حفظ"})})
assert not P.controleer(taal)[1], P.controleer(taal)[1]
P.installeer_pakket(con, basis, P.pak_in(taal))
P.zet_aan(con, basis, "tester.taal", True)
assert P.vertaling(con, basis)["code"] == "nl"
P.zet_instellingen(con, basis, "tester.taal", {"taal": "ar"})
v = P.vertaling(con, basis)
assert v["richting"] == "rtl" and v["teksten"] == {"Opslaan": "حفظ", "Sluiten": "Close"}, v
P.zet_instellingen(con, basis, "tester.taal", {"terugval": "nl"})
assert P.vertaling(con, basis)["teksten"] == {"Opslaan": "حفظ"}
assert P.samenvattingstaal(con, basis) == {"code": "ar", "naam": "Arabisch"}   # standaard: zelfde taal als de app
P.zet_instellingen(con, basis, "tester.taal", {"samenvatting": "nl"})
assert P.samenvattingstaal(con, basis)["code"] == "nl"
P.zet_instellingen(con, basis, "tester.taal", {"taal": "nl", "samenvatting": "en"})
assert P.vertaling(con, basis) == {"code": "nl"} and P.samenvattingstaal(con, basis)["naam"] == "Engels"
P.verwijder(con, basis, "tester.taal")
assert P.vertaling(con, basis) == {"code": "nl"} and P.samenvattingstaal(con, basis)["code"] == "nl"
kapot = maak(TMP / "bron" / "taal2", {**BASIS, "id": "tester.taal2", "soort": "uitbreiding",
                                     "talen": [{"code": "en", "naam": "E", "bestand": "weg.json"}]})
assert len(P.controleer(kapot)[1]) >= 2
print("Talen: ok")

# --- beveiliging (0.6.2)
# 1. eigen naamruimte en overschrijven vanuit een bestand
nep = maak(TMP / "bron" / "nep", {**BASIS, "id": "collegio-app.nep", "soort": "uitbreiding"})
try:
    P.installeer_pakket(con, basis, P.pak_in(nep), bron="bestand")
    raise AssertionError("collegio-app. uit een bestand")
except P.PluginFout as e:
    assert "alleen uit de winkel" in str(e)
P.installeer_pakket(con, basis, P.pak_in(nep), bron="meegeleverd", geverifieerd=True)
kopie = maak(TMP / "bron" / "kopie", {**BASIS, "id": "tester.winkelkopie", "soort": "uitbreiding"})
P.installeer_pakket(con, basis, P.pak_in(kopie), bron="winkel")
try:
    P.installeer_pakket(con, basis, P.pak_in(kopie), bron="bestand")
    raise AssertionError("winkelplugin stil vervangen")
except P.VervangVraag:
    pass
P.installeer_pakket(con, basis, P.pak_in(kopie), bron="bestand", vervang=True)
assert P.staat(con)["tester.winkelkopie"]["bron"] == "bestand"
assert next(x for x in P.lijst(con, basis) if x["id"] == "tester.winkelkopie")["bron"] == "bestand"
P.verwijder(con, basis, "tester.winkelkopie"); P.verwijder(con, basis, "collegio-app.nep")
# 2. padcontrole: een map met een langere naam ernaast telt niet als binnen
(TMP / "pp" / "x").mkdir(parents=True, exist_ok=True); (TMP / "pp" / "x-iets").mkdir(exist_ok=True)
assert P.binnen(TMP / "pp" / "x", TMP / "pp" / "x" / "a.png") and not P.binnen(TMP / "pp" / "x", TMP / "pp" / "x" / ".." / "x-iets" / "a.png")
# 3. schrijfwensen: zichtbaar als recht, verborgen tekens weg, begrensd
sj = maak(TMP / "bron" / "sj", {**BASIS, "id": "tester.sj", "soort": "uitbreiding",
          "sjablonen": [{"naam": "Stijl", "tekst": "Kort\u202e schrijven\u200b."}, {"naam": "Lang", "tekst": "x" * 7999}, {"naam": "Nog", "tekst": "y" * 7999}]})
_, f, w = P.controleer(sj)
assert not f and any("schrijfwensen" in x for x in w), w
P.installeer_pakket(con, basis, P.pak_in(sj)); P.zet_aan(con, basis, "tester.sj", True)
st = [x for x in P.sjablonen(con, basis) if x["plugin"] == "Test"]
assert st[0]["tekst"] == "Kort schrijven." and sum(len(x["tekst"]) for x in st[:3]) == P.SJABLOON_TOTAAL, [len(x["tekst"]) for x in st]
assert any(r["recht"] == "schrijfwensen" for r in next(x for x in P.lijst(con, basis) if x["id"] == "tester.sj")["rechten"])
P.verwijder(con, basis, "tester.sj")
print("Beveiliging: ok")

winkel = Path("/home/claude/winkelplugins")
if winkel.exists():
    for d in sorted(winkel.iterdir()):
        if (d / "plugin.json").exists():
            _, f, w = P.controleer(d)
            assert not f and not w, (d.name, f, w)
    print("Winkelplugins: ok")

print("\nALLE PLUGINTESTS GESLAAGD")

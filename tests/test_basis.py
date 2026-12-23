"""End-to-end test zonder GPU: echte PDF/PPTX, nagebootste transcriptie.

Draaien: python -m pytest tests  (of: python tests/test_basis.py)
"""

import asyncio
import os
import re
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ONDERWERPEN = [
    ("Onrechtmatige daad", "Art. 6:162 BW vereisten: onrechtmatigheid, toerekenbaarheid, schade, causaal verband, relativiteit"),
    ("Onrechtmatigheid", "Inbreuk op een recht, doen of nalaten in strijd met wettelijke plicht of ongeschreven recht"),
    ("Toerekenbaarheid", "Schuld of krachtens de wet of verkeersopvattingen, art. 6:162 lid 3 BW"),
    ("Relativiteit", "Art. 6:163 BW: geschonden norm moet strekken tot bescherming tegen deze schade"),
    ("Kelderluik-arrest", "HR 5 november 1965 Kelderluik: gevaarzetting, kans op ongeval, oplettendheid"),
    ("Wanprestatie", "Art. 6:74 BW tekortkoming in de nakoming, verzuim, ingebrekestelling art. 6:82 BW"),
]

TRANSCRIPT = [
    # (onderwerp-index, tekst) – elk ~60 s
    (0, "Goedemorgen. Vandaag behandelen we de onrechtmatige daad, artikel 6:162 BW. Er zijn vijf vereisten: onrechtmatigheid, toerekenbaarheid, schade, causaal verband en relativiteit."),
    (0, "Die vijf vereisten moet je op het tentamen allemaal toetsen, in deze volgorde, ook als ze evident lijken."),
    (1, "Eerst de onrechtmatigheid. Lid 2 noemt drie gronden: inbreuk op een recht, doen of nalaten in strijd met een wettelijke plicht, en strijd met het ongeschreven recht."),
    (1, "Bij inbreuk op een recht denk je aan eigendom of persoonlijkheidsrechten. Het ongeschreven recht is de maatschappelijke zorgvuldigheid."),
    (2, "Dan toerekenbaarheid, lid 3. Toerekening kan op grond van schuld, of krachtens de wet of de verkeersopvattingen."),
    (3, "Relativiteit staat in artikel 6:163 BW. De geschonden norm moet strekken tot bescherming tegen de schade zoals die is geleden."),
    (4, "Dan het Kelderluik-arrest van de Hoge Raad uit 1965. Gevaarzetting: hoe groot is de kans op een ongeval, hoe ernstig de gevolgen, hoe bezwaarlijk zijn voorzorgsmaatregelen en mocht men oplettendheid verwachten."),
    (4, "Het kelderluik stond open in café Sjouwerman en iemand viel erin. De Kelderluik-criteria gebruik je bij gevaarzetting."),
    (5, "Tot slot een vooruitblik naar wanprestatie, artikel 6:74 BW. Een tekortkoming in de nakoming, en vaak is verzuim nodig via een ingebrekestelling, artikel 6:82."),
]


def maak_pdf(pad: Path):
    from reportlab.lib.pagesizes import landscape, A4
    from reportlab.pdfgen import canvas
    c = canvas.Canvas(str(pad), pagesize=landscape(A4))
    for titel, tekst in ONDERWERPEN:
        c.setFont("Helvetica-Bold", 28); c.drawString(60, 500, titel)
        c.setFont("Helvetica", 16); c.drawString(60, 440, tekst[:95]); c.drawString(60, 410, tekst[95:])
        c.showPage()
    c.save()


def maak_pptx(pad: Path):
    from pptx import Presentation
    prs = Presentation()
    for titel, tekst in ONDERWERPEN[:2]:
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = titel
        s.placeholders[1].text = tekst
        s.notes_slide.notes_text_frame.text = f"Notitie bij {titel}"
    prs.save(str(pad))


def test_alles():
    tmp = Path(tempfile.mkdtemp())
    os.environ["STUDIEHULP_MAP"] = str(tmp)
    from studiehulp import db, materiaal, pipeline, transcribe
    from studiehulp.config import laad_config

    cfg = laad_config()
    week3 = cfg.inbox / "Verbintenissenrecht" / "Week 3"
    week3.mkdir(parents=True)
    maak_pdf(week3 / "Slides week 3 onrechtmatige daad.pdf")
    (week3 / "Hoorcollege 3.mp4").write_bytes(b"nep-audio")
    maak_pptx(cfg.inbox / "Verbintenissenrecht" / "wk04 werkgroep.pptx")
    oud = time.time() - 60
    for p in cfg.inbox.rglob("*.*"):
        os.utime(p, (oud, oud))

    # Transcriptie nabootsen: 9 blokken van 60 s, elk opgeknipt in 3 segmenten.
    def nep_transcribeer(pad, cfg, jargon="", log=print):
        assert "Haviltex" in jargon
        segs = []
        for i, (_, tekst) in enumerate(TRANSCRIPT):
            zinnen = tekst.split(". ")
            for j, z in enumerate(zinnen):
                segs.append((i * 60 + j * 60 / len(zinnen), i * 60 + (j + 1) * 60 / len(zinnen), z))
        return len(TRANSCRIPT) * 60.0, iter(segs)

    transcribe.transcribeer = nep_transcribeer
    n = pipeline.verwerk_alles(cfg, log=lambda m: None)
    assert n == 3, n

    con = db.verbind(cfg.db_pad)
    codes = {r["code"]: r["status"] for r in con.execute("SELECT code, status FROM bronnen")}
    assert codes == {"W3-S1": "klaar", "W3-A1": "klaar", "W4-S1": "klaar"}, codes
    assert not any(cfg.inbox.rglob("*.*")), "inbox moet leeg zijn"

    # Koppeling: elk transcriptblok hoort bij de juiste slide
    rijen = con.execute("""SELECT g.start, s.nr FROM segmenten g JOIN koppelingen k ON k.segment_id = g.id
                           JOIN slides s ON s.id = k.slide_id ORDER BY g.start""").fetchall()
    per_blok = {}
    for r in rijen:
        per_blok.setdefault(int(r["start"] // 60), set()).add(r["nr"])
    verwacht = {i: {ow + 1} for i, (ow, _) in enumerate(TRANSCRIPT)}
    goed = sum(per_blok.get(i) == verwacht[i] for i in verwacht)
    print(f"Slidekoppeling: {goed}/{len(verwacht)} blokken juist")
    assert goed >= len(verwacht) - 1, (per_blok, verwacht)

    # Handmatig anker: een zin in minuut 2 vastzetten op slide 1 en kijken of dat blijft na herkoppelen
    seg = con.execute("SELECT g.id FROM segmenten g WHERE g.start >= 120 ORDER BY g.start LIMIT 1").fetchone()["id"]
    slide1 = con.execute("SELECT s.id FROM slides s JOIN bronnen b ON b.id = s.bron_id WHERE b.code = 'W3-S1' AND s.nr = 1").fetchone()["id"]
    con.execute("INSERT INTO slide_ankers (segment_id, slide_id, gemaakt) VALUES (?,?,?)", (seg, slide1, db.nu()))
    pipeline.koppel_week(cfg, con, 1, 3)
    assert con.execute("SELECT slide_id FROM koppelingen WHERE segment_id = ?", (seg,)).fetchone()[0] == slide1
    con.execute("DELETE FROM slide_ankers"); pipeline.koppel_week(cfg, con, 1, 3)
    assert pipeline.herkoppel_alles(cfg, con) == 0, "versie al bijgewerkt"
    assert pipeline.herkoppel_alles(cfg, con, forceer=True) == 1
    print("Slide-anker: ok")

    print(materiaal.overzicht(con))
    wm = materiaal.week_materiaal(con, "Verbintenissen", 3)
    assert "[W3-A1 0:00]" in wm and "▸ Slide [W3-S1 p5]" in wm and "[W3-S1 p6]" in wm
    print(wm[:1500])

    z = materiaal.zoek(con, "Verbintenissenrecht", "kelderluik gevaarzetting")
    assert "W3-A1" in z and "W3-S1 p5" in z, z
    print(z)

    b = materiaal.toon_bron(con, "Verbintenissenrecht", "W3-A1 6:30")
    assert "Kelderluik" in b and "p5" in b, b
    b2 = materiaal.toon_bron(con, "Verbintenissenrecht", "[W3-S1 p5]")
    assert "Besproken in [W3-A1 6:00]" in b2, b2
    print(b2)

    sv = ("# Week 3\n\n## Onrechtmatige daad\nArt. 6:162 BW kent vijf vereisten die je allemaal toetst [W3-A1 0:00; W3-S1 p1].\n\n"
          "Kelderluik: gevaarzetting met vier criteria [W3-A1 6:00].\n\n"
          "Fout: [W3-A9 1:00] en [W3-S1 p99] en [W3-A1 59:00].\n\n"
          "Deze alinea is inhoudelijk maar heeft geen enkele bronverwijzing, wat bij een tentamensamenvatting niet de bedoeling is.")
    rap = materiaal.sla_samenvatting_op(con, cfg, "Verbintenissenrecht", "week", "Week 3", sv)
    print(rap)
    assert "Geldige bronverwijzingen: 3" in rap and "bestaat niet: [W3-A9 1:00]" in rap
    assert "slide bestaat niet" in rap and "tijd na einde" in rap and "1 inhoudelijke alinea" in rap
    md = (cfg.samenvattingen / "Verbintenissenrecht" / "Week 03.md").read_text(encoding="utf-8")
    assert "W3-A1: Hoorcollege 3.mp4" in md
    assert "versie 1" in materiaal.lees_samenvatting(con, "Verbintenissenrecht", "week", "3")

    print(materiaal.stel_onderwerpen_in(con, "Verbintenissenrecht",
                                        [{"naam": "Onrechtmatige daad", "beschrijving": "6:162", "weken": [3]}]))
    print(materiaal.sla_vragen_op(con, "Verbintenissenrecht", [
        {"vraag": "Noem de vereisten van 6:162 BW", "antwoord": "...", "week": 3, "onderwerp": "Onrechtmatige daad",
         "bronnen": "[W3-A1 0:00]"},
        {"vraag": "Wat is het Kelderluik-arrest?", "antwoord": "...", "soort": "mc", "opties": ["a", "b"], "week": 3,
         "onderwerp": "Onrechtmatige daad"},
    ]))
    ov = materiaal.oefenvragen(con, "Verbintenissenrecht", 5)
    assert "Opties: a | b" in ov
    print(materiaal.registreer_antwoord(con, 1, 1.0))
    print(materiaal.registreer_antwoord(con, 2, 0.2))
    print(materiaal.voortgang(con, "Verbintenissenrecht"))
    print(materiaal.voeg_jargon_toe(con, "Verbintenissenrecht", ["Sjouwerman", "Kelderluik"]))

    # Begeleid oefenen: leerlijn bepaalt de volgorde, binnen een onderwerp van basis naar tentamenniveau, lege uitleg valt weg
    from studiehulp import oefenen
    print(materiaal.sla_vragen_op(con, "Verbintenissenrecht", [
        {"vraag": "Pas 6:162 toe op de casus", "antwoord": "…", "soort": "open", "week": 2, "onderwerp": "Schade", "niveau": 3,
         "stappen": [{"vraag": "Is er een onrechtmatige daad?", "antwoord": "Ja", "uitleg": ""}, {"vraag": "", "antwoord": ""}]},
        {"vraag": "Wat is schade?", "antwoord": "B. Nadeel", "soort": "mc", "opties": ["A. Winst", "B. Nadeel"], "week": 2,
         "onderwerp": "Schade", "niveau": 1, "uitleg_per_optie": ["", ""], "voorbeeld": "Een kapotte fiets."},
    ]))
    print(materiaal.sla_leerlijn_op(con, "Verbintenissenrecht", [
        {"onderwerp": "Schade", "volgorde": 1, "inleiding": "Eerst de schade.", "leerdoel": "Schade herkennen."},
        {"onderwerp": "Onrechtmatige daad", "volgorde": 2, "week": 3}]))
    b = oefenen.begeleid(con, {"vakken": ["Verbintenissenrecht"], "weken": [], "onderwerp": ""})
    namen = [o["onderwerp"] for o in b["onderwerpen"]]
    assert namen[:2] == ["Schade", "Onrechtmatige daad"], namen
    sch = b["onderwerpen"][0]
    assert sch["inleiding"] == "Eerst de schade." and [v["vraag"] for v in sch["vragen"]] == ["Wat is schade?", "Pas 6:162 toe op de casus"]
    eerste, tweede = sch["vragen"]
    assert eerste["begeleiding"]["uitleg_per_optie"] == [] and eerste["begeleiding"]["voorbeeld"] == "Een kapotte fiets."
    assert len(tweede["begeleiding"]["stappen"]) == 1 and tweede["begeleiding"]["niveau"] == 3
    gewoon = [v for o in b["onderwerpen"] for v in o["vragen"] if v["vraag"].startswith("Noem")][0]
    assert gewoon["begeleiding"] is None
    print("Begeleid oefenen: ok")

    # Opmaak uit samenvattingen: geen scripts of javascript:-links, wel gewone opmaak
    from studiehulp.veilig import schoon_html
    assert schoon_html('<p>x<img src=a onerror="fetch(1)"><script>1</script></p>') == '<p>x<img src="a"></p>'
    assert "javascript" not in schoon_html('<a href=" java\tscript:alert(1)">x</a>')
    assert schoon_html('<blockquote class="tip"><p><strong>Tip</strong></p></blockquote>') == '<blockquote class="tip"><p><strong>Tip</strong></p></blockquote>'
    print("Veilige opmaak: ok")

    # Paden: vaknamen als '..' en paden die buiten de map van Collegio vallen, worden geweigerd (CWE-22)
    from studiehulp.veilig import mapnaam, onder
    for slecht in ("..", ".", "...", " .. ", "CON", "nul.txt", "", "/"):
        try:
            mapnaam(slecht)
            raise AssertionError(slecht)
        except ValueError:
            pass
    assert mapnaam("a/../b") == "a..b" and mapnaam("Vak.") == "Vak"
    for delen in (("..", "Week onbekend"), ("Vak", ".."), ("Vak", "..", "..", "x.pdf"), ("..\\..",)):
        try:
            onder(cfg.inbox, *delen)
            raise AssertionError(delen)
        except ValueError:
            pass
    assert onder(cfg.inbox, "Vak", "Week 1", "a.pdf") == cfg.inbox / "Vak" / "Week 1" / "a.pdf"
    try:
        db.maak_vak(con, "..")
        raise AssertionError("vak '..' aangemaakt")
    except ValueError:
        pass
    con.execute("INSERT INTO vakken (naam, jargon, aangemaakt) VALUES ('..', '', ?)", (db.nu(),)); con.commit()
    db._migreer(con)                                         # oude, onveilige naam krijgt een neutrale naam
    assert not con.execute("SELECT 1 FROM vakken WHERE naam = '..'").fetchone()
    assert materiaal._bestandsnaam("..") == "onbenoemd" and materiaal._bestandsnaam("Week 01.") == "Week 01"
    print("Paden binnen de map van Collegio: ok")

    # Dubbel bestand wordt herkend
    (cfg.inbox / "Verbintenissenrecht").mkdir(exist_ok=True)
    import shutil
    origineel = next(cfg.bestanden.rglob("Slides week 3*.pdf"))
    shutil.copy(origineel, cfg.inbox / "Verbintenissenrecht" / "kopie.pdf")
    os.utime(cfg.inbox / "Verbintenissenrecht" / "kopie.pdf", (oud, oud))
    meldingen = []
    pipeline.verwerk_alles(cfg, log=meldingen.append)
    assert any("staat er al in als W3-S1" in m for m in meldingen), meldingen

    # Oefentoets: in map Oefentoetsen en via bestandsnaam, plus docx
    tmap = cfg.inbox / "Verbintenissenrecht" / "Oefentoetsen"; tmap.mkdir(parents=True)
    from reportlab.pdfgen import canvas as rc
    c = rc.Canvas(str(tmap / "Proeftentamen 2025.pdf"))
    c.drawString(60, 760, "Vraag 1 (10 punten): Bespreek de vereisten van art. 6:162 BW in de casus van Piet."); c.showPage()
    c.drawString(60, 760, "Antwoordmodel vraag 1: onrechtmatigheid, toerekenbaarheid, schade, causaliteit, relativiteit."); c.showPage(); c.save()
    import zipfile
    with zipfile.ZipFile(cfg.inbox / "Verbintenissenrecht" / "Tentamen 2024.docx", "w") as z:
        z.writestr("word/document.xml", '<w:document><w:body><w:p><w:r><w:t>Vraag 2: wanneer is een debiteur in verzuim?</w:t></w:r></w:p></w:body></w:document>')
    for p_ in cfg.inbox.rglob("*.*"):
        os.utime(p_, (oud, oud))
    meld = []
    pipeline.verwerk_alles(cfg, log=meld.append)
    assert any("-> T1" in m for m in meld) and any("-> T2" in m for m in meld), meld
    lt = materiaal.lijst_toetsen(con, "Verbintenissenrecht"); print(lt)
    assert "T1: Proeftentamen 2025.pdf (2 pagina's)" in lt and "T2: Tentamen 2024.docx" in lt
    assert "verzuim" in materiaal.lees_toets(con, "Verbintenissenrecht", "T2")
    assert "Antwoordmodel" in materiaal.toon_bron(con, "Verbintenissenrecht", "T1 p2")
    zt = materiaal.zoek(con, "Verbintenissenrecht", "Piet"); assert "[T1 p1] (oefentoets)" in zt, zt
    rap = materiaal.sla_samenvatting_op(con, cfg, "Verbintenissenrecht", "totaal", "", "Toetsvraag over 6:162 [T1 p1]. Fout [T1 p9] en [T7].")
    assert "Geldige bronverwijzingen: 1" in rap and "pagina bestaat niet: [T1 p9]" in rap and "bestaat niet: [T7]" in rap, rap
    assert "T1 (oefentoets)" in (cfg.samenvattingen / "Verbintenissenrecht" / "Totaal.md").read_text(encoding="utf-8")

    # Markeringen uit de lezer zijn voor Claude leesbaar
    con.execute("""INSERT INTO annotaties (vak_id, niveau, sleutel, versie, kleur, citaat, opmerking, aangemaakt, gewijzigd)
                   VALUES (1, 'week', '3', 1, 'roze', 'vijf vereisten', 'Waarom deze volgorde?', 'x', 'x')""")
    con.commit()
    mk = materiaal.markeringen(con, "Verbintenissenrecht", "Snap ik niet")
    assert "[Snap ik niet] \"vijf vereisten\"" in mk and "Waarom deze volgorde?" in mk, mk
    assert "Geen markeringen" in materiaal.markeringen(con, "Verbintenissenrecht", "Belangrijk")
    con.execute("DELETE FROM annotaties"); con.commit()

    # MCP-server: tools en prompts zichtbaar en aanroepbaar
    from studiehulp import mcp_server
    async def mcp_check():
        tools = await mcp_server.mcp.list_tools()
        namen = sorted(t.name for t in tools)
        print("MCP-tools:", namen)
        assert len(namen) == 21 and "uitspraak" not in namen   # neutrale kern: geen rechtenonderdelen
        res = await mcp_server.mcp.call_tool("zoek", {"vak": "Verbintenissenrecht", "zoekterm": "relativiteit"})
        print(str(res)[:400])
        prompts = await mcp_server.mcp.list_prompts()
        assert {p.name for p in prompts} == {"weeksamenvatting", "totaalsamenvatting", "oefenen", "toets_simuleren", "casus_maken"}
        try:
            await mcp_server.mcp.call_tool("jurisprudentie_materiaal", {"vak": "Verbintenissenrecht"})
            raise AssertionError("rechtentool zonder pakket")
        except Exception as e:  # noqa: BLE001
            assert "pakket Rechten" in str(e), e
        from studiehulp import plugins as P
        P.installeer_meegeleverd(con, cfg.basis, P.RECHTEN_PAKKET)
        assert len(await mcp_server.mcp.list_tools()) == 25
        assert {p.name for p in await mcp_server.mcp.list_prompts()} >= {"jurisprudentie", "praktijkzaak_maken"}
        assert P.markering_namen(con, cfg.basis)["blauw"] == "Wetsartikel / arrest"
        P.verwijder(con, cfg.basis, P.RECHTEN_PAKKET)
        assert P.markering_namen(con, cfg.basis)["blauw"] == "Bron / verwijzing"
    asyncio.run(mcp_check())
    # Deelversie voor klasgenoten: leesbare bronnen, geen codes meer, PDF en HTML
    from studiehulp import delen
    if con.execute("SELECT COUNT(*) FROM samenvattingen s JOIN vakken v ON v.id = s.vak_id WHERE v.naam = 'Verbintenissenrecht'").fetchone()[0]:
        naam, titel, body = delen.bouw(con, "Verbintenissenrecht", "alles")
        assert not re.search(r"\[W\d+-[AS]\d+", body), body[:500]
        assert delen.als_pdf(titel, body)[:4] == b"%PDF"
        _, _, kaal = delen.bouw(con, "Verbintenissenrecht", "alles", bronnen="weg")
        assert 'class="bron"' not in kaal
        assert "<html" in delen.als_html(titel, body)
        print("Deelversie: ok")

    # oefenvragen, antwoorden, voorbeeldcasus en Aanvulling-blokken tellen niet als 'zonder bron'
    from studiehulp.materiaal import _zonder_eigen_delen
    t = ("## 1. Stof\nInhoud.\n\n> **Aanvulling:** eigen\n> - nog een regel\n\n"
         "## Voorbeeldcasus: x\nCasus.\n\n## Oefenvragen\nVraag.\n## Antwoorden\nUitleg.\n")
    rest = _zonder_eigen_delen(t)
    assert "Inhoud" in rest and not any(w in rest for w in ("eigen", "nog een regel", "Casus", "Vraag", "Uitleg")), rest
    print("Brontelling zonder eigen delen: ok")

    # tekstherkenning: labels uit de ANS-inzage netjes maken
    from studiehulp.ocr import _netjes
    n = _netjes("optie a\nV/ Juiste antwoord\noptie b\nX Geselecteerd antwoord\nDe Juiste antwoord staat hier")
    assert "✓ Juiste antwoord (= de optie hierboven)" in n and "✗ Geselecteerd antwoord (= de optie hierboven)" in n
    assert "De Juiste antwoord staat hier" in n
    print("Tekstherkenning-opschoning: ok")

    # kennisclips: Panopto-video's herkennen in Canvas-HTML
    from studiehulp.panopto import panopto_ids_in
    g = "0a1b2c3d-1111-2222-3333-444455556666"
    assert panopto_ids_in(f'<iframe src="https://eur.cloud.panopto.eu/Panopto/Pages/Embed.aspx?id={g}&amp;a=1">') \
        == [("https://eur.cloud.panopto.eu/Panopto", g)]
    assert panopto_ids_in("/courses/1/external_tools/retrieve?url=https%3A%2F%2Feur.cloud.panopto.eu%2FPanopto"
                          f"%2FLTI%2FLTI.aspx%3Fcustom_context_delivery%3D{g}")[0][1] == g
    assert panopto_ids_in(f'https://eur.cloud.panopto.eu/Panopto/Pages/Sessions/List.aspx#folderID="{g}"') == []
    print("Kennisclips herkennen: ok")

    # studiebronnen uit Canvas: ECLI's uit links halen en in één vaste vorm zetten
    from studiehulp.canvas import ecli_overzicht, html_naar_tekst
    t = html_naar_tekst('<ul><li><a href="https://uitspraken.rechtspraak.nl/details?id=ECLI%3ANL%3AHR%3A1921%3A110">'
                        'HR 23 mei 1921, Elektriciteit</a></li><li>Mensenroof: ECLI:NL:HR:1985:AC8754</li></ul>')
    o = ecli_overzicht(t)
    assert "HR 23 mei 1921, ECLI:NL:HR:1921:110 (Elektriciteit)" in o and "ECLI:NL:HR:1985:AC8754 (Mensenroof)" in o, o
    print("Studiebronnen uit Canvas: ok")

    # oefenen in de app: vragen uit een samenvatting, juiste optie en toetscijfer
    from studiehulp import oefenen
    md = ("# Week 1\n\n## Oefenvragen\n\n**Vraag 1.** Wat is 1+1?\n\n- A. 1\n- B. 2\n- C. 3\n\n"
          "**Vraag 2.** Leg uit.\n\n## Antwoorden\n\n**1. B.** [W1-A1 1:00]. Omdat het zo is.\n\n**2.** Zo dus.\n")
    vr = oefenen.lees_oefenvragen(md)
    assert vr[0]["soort"] == "mc" and vr[0]["antwoord"] == "B. 2" and vr[0]["toelichting"] == "Omdat het zo is.", vr
    assert vr[1]["soort"] == "open" and vr[1]["antwoord"] == "Zo dus.", vr
    assert oefenen.juiste_index(["A. x", "B. y", "C. z"], "C") == 2
    assert oefenen.juiste_index(["x", "y", "z"], "y") == 1
    assert oefenen.toetscijfer(40, 40) == 10.0 and oefenen.toetscijfer(10, 40) == 1.0 and oefenen.toetscijfer(25, 40) == 5.5
    print("Oefenen: ok")

    # Casus, invulcasus en praktijkzaak: controle
    from studiehulp import oefenstukken
    f, _ = oefenstukken.controleer("casus", {"titel": "t", "weken": [1], "casus": "x" * 100, "vragen": [{"vraag": "v", "modelantwoord": "m", "beoordeling": [{"punt": "p", "punten": 1}]}]})
    assert any("2 tot 5" in x for x in f), f
    f, _ = oefenstukken.controleer("invul", {"titel": "t", "weken": [1], "casus": "x" * 100, "opdrachten": [
        {"tekst": "a [[1]] b [[2]]", "gaten": [{"id": 1, "antwoord": "x"}], "afleiders": ["y", "z"]}] * 2})
    assert any("komen niet overeen" in x for x in f), f
    kn = {"a": {"keuzes": [{"tekst": "1", "naar": "b", "les": "l", "punten": 1}, {"tekst": "2", "naar": "c", "les": "l", "punten": -1}]},
          "b": {"einde": {"uitkomst": "goed", "nabespreking": "n"}}, "c": {"einde": {"uitkomst": "slecht", "nabespreking": "n"}}}
    f, w = oefenstukken.controleer("zaak", {"titel": "t", "rol": "Advocaat", "weken": [1], "start": "a", "knopen": kn, "dossier": []})
    assert not f and any("beslismomenten" in x for x in w), (f, w)
    print("Oefenstukken: ok")

    print("\nALLE TESTS GESLAAGD")


if __name__ == "__main__":
    test_alles()

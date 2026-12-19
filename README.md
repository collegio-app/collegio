# Collegio

Collegio zet je hoorcolleges, slides en oefentoetsen om in doorzoekbaar studiemateriaal, per vak en per lesweek. Met Claude Desktop maak je er samenvattingen en oefenvragen van, met bij elke bewering een bronverwijzing die je met één klik naloopt.

Collegio is gemaakt door studenten, voor studenten. Het is geen dienst van een universiteit of hogeschool.

## Wat Collegio doet

- **Ophalen** – Collegio haalt opnames en bestanden op uit Canvas en Panopto, met je eigen account. Je kunt ook zelf bestanden toevoegen.
- **Uitschrijven** – Opnames worden op je eigen computer omgezet naar tekst. Collegio kijkt zelf wat je computer kan en kiest de snelste instellingen.
- **Lezen en markeren** – Samenvattingen lees je in de lezer, waar je kunt markeren en opmerkingen kunt maken.
- **Leren** – Oefenvragen, casussen en een herhaalschema, met je voortgang per onderwerp.
- **Plannen** – Een studieplanning met wat er vandaag aan de beurt is.

Collegio heeft geen vaste studierichting. Wat specifiek is voor een studie, zoals jurisprudentie voor rechten, voeg je toe als pakket onder Plugins.

## Privacy

Opnames, transcripten en samenvattingen blijven op je eigen computer. Collegio heeft geen eigen servers.

Gebruik je Claude Desktop, dan kan Claude tekst uit Collegio opvragen om samen te vatten of je te overhoren. Geluid en beeld van opnames gaan nooit naar Claude. Onder Instellingen › Claude zet je de koppeling op alleen lezen of helemaal uit.

## Installeren (Windows 10 en 11)

1. Download **Collegio-Setup.exe** onder [Releases](https://github.com/collegio-app/collegio/releases).
2. Dubbelklik op het bestand. Meldt Windows dat het je pc heeft beveiligd, klik dan op **Meer informatie** en daarna op **Toch uitvoeren**. Dat komt doordat Collegio nog geen betaald certificaat heeft.
3. Klik op **Akkoord, installeren** en wacht. Dat duurt meestal 5 tot 15 minuten; je hoeft niets te doen. Ontbreekt Python, dan installeert Collegio dat zelf.
4. Klik op **Collegio openen**. Je vindt Collegio daarna op je bureaublad en in het Startmenu.
5. Wil je Claude gebruiken? Installeer dan Claude Desktop en kies in Collegio Instellingen › Koppelingen › Claude Desktop › Koppelen. Sluit Claude Desktop daarna helemaal af en start het opnieuw.

Zonder NVIDIA-videokaart werkt alles ook. Het uitschrijven van colleges duurt dan ongeveer zo lang als het college zelf.

Bijwerken doe je door een nieuwere Collegio-Setup.exe te starten. Verwijderen gaat via Instellingen › Apps in Windows. Je vakken en samenvattingen blijven in beide gevallen bewaard; die staan apart in `%USERPROFILE%\Studiehulp`.

Liever met de hand? Pak de zip uit en dubbelklik **Installeren.bat**.

## Plugins

Met plugins pas je Collegio aan: een ander thema, een andere indeling, extra meldingen of een pakket voor je studierichting. Plugins vind je in Collegio onder Plugins › Ontdekken en op [de pluginwinkel](https://collegio-app.github.io/collegio-plugins/). Zelf een plugin maken? Lees [PLUGINS.md](PLUGINS.md).

## Licentie

Collegio is vrije software onder de [GNU General Public License, versie 3 of later](LICENSE). Je mag het gebruiken, bestuderen, aanpassen en delen. Wie een aangepaste versie verspreidt, doet dat onder dezelfde licentie.

Plugins die alleen via de plugin-interface werken, mogen een eigen licentie hebben. Die uitzondering staat in [LICENTIE-PLUGINS.md](LICENTIE-PLUGINS.md).

Collegio wordt geleverd zonder garantie. Lees ook de [voorwaarden](https://github.com/collegio-app/collegio-plugins/blob/main/VOORWAARDEN.md).

## Meedoen

Fouten en ideeën kun je melden als issue. Beveiligingsproblemen meld je niet in een openbaar issue, maar via het contactadres in de voorwaarden.

Tests draaien met `python tests/test_basis.py` en `python tests/test_plugins.py`.

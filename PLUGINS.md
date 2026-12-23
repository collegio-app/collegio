# Plugins maken voor Collegio

Deze handleiding legt uit hoe je een plugin voor Collegio maakt. Een plugin is een map met een bestand `plugin.json` en eventueel andere bestanden, zoals afbeeldingen, een stylesheet of een paneel. Deze versie van de handleiding hoort bij **plugin-versie 1.4**.

Het uitgangspunt: je krijgt veel vrijheid in wat je bouwt, maar Collegio bewaakt altijd de grenzen. Een plugin kan het uiterlijk aanpassen, Claude sturen, meldingen geven, kaarten op het dashboard zetten en zelfs eigen schermen tonen, zonder dat hij ongemerkt bij gegevens of het internet kan.

## Soorten plugins

Er zijn twee soorten plugins:

- **Instellingen-plugins** – Thema's, samenvattingsstijlen, meldingsregels, dashboardkaarten en panelen. Ze voeren geen code uit op de computer zelf. Panelen draaien wel JavaScript, maar volledig afgeschermd (zie hieronder). Deze plugins worden automatisch gecontroleerd.
- **Code-plugins** – Plugins met een eigen Python-bestand (`plugin.py`). Ze kunnen meer, en worden daarom eerst nagelezen. Daarna krijgen ze het label **Nagelezen**. Tot die tijd laden ze alleen bij de maker zelf, in de ontwikkelaarsmodus.

## plugin.json

Elke plugin begint met een `plugin.json`:

```json
{
  "id": "jan.donker-thema",
  "naam": "Donker",
  "versie": "1.0.0",
  "soort": "thema",
  "beschrijving": "Een rustig donker thema voor 's avonds.",
  "maker": { "naam": "Jan Jansen", "github": "janjansen" },
  "collegio": ">=1.1",
  "icoon": "icoon.png",
  "rechten": [],
  "privacy": { "stuurt_naar": [] }
}
```

- **id** – In de vorm `maker.naam`, met kleine letters, cijfers en streepjes. Het id blijft altijd hetzelfde, ook bij nieuwe versies.
- **versie** – In de vorm `1.0.0`. Bij elke publicatie verhoog je dit nummer; de knop Publiceren doet dat voor je.
- **soort** – `thema` of `uitbreiding`.
- **collegio** – Voor welke plugin-versie van Collegio je plugin gemaakt is, bijvoorbeeld `>=1.1`.
- **icoon** – Optioneel: een png of svg in de map, het liefst 128 × 128 pixels.
- **plek** – Optioneel: gebruik `koppelingen` als de instellingen bij Instellingen › Koppelingen horen, zoals bij een koppeling met Moodle.

### Rechten

Een plugin noemt vooraf alles wat hij mag. De student ziet dit voordat hij de plugin installeert.

| recht | betekenis |
|---|---|
| `netwerk` | maakt verbinding met internet (alleen code-plugins); noem de adressen onder `privacy.stuurt_naar` |
| `inloggen` | opent een inlogvenster voor een website |
| `bestanden_lezen` | leest vakken, weken en samenvattingen |
| `bestanden_schrijven` | voegt bestanden of samenvattingen toe |
| `planning` | leest de planning en mag taken afvinken |
| `meldingen` | laat meldingen zien |
| `claude` | geeft Claude extra gereedschap |
| `indeling` | mag de student het dashboard en het menu vrij laten indelen (sinds 1.3) |
| `ontwikkelaar` | mag in de ontwikkelaarsmodus gebeurtenissen bekijken en afvuren, manifesten controleren en plugins herladen (sinds 1.3) |
| `schrijfwensen` | geeft Claude schrijfwensen voor samenvattingen via `sjablonen`; Collegio toont dit recht ook zelf als je het vergeet (sinds 0.6.3) |

### Vaste regels

Een paar regels gelden voor elke plugin, zonder uitzondering:

1. Opnames en transcripten verlaten **nooit** de computer van de student.
2. Een plugin noemt al zijn rechten en elk adres waar hij gegevens heen stuurt.
3. Geen schadelijke of verborgen code, en niets wat de beveiliging van Collegio omzeilt.

### Beveiliging in Collegio

Sinds Collegio 0.6.3 bewaakt de app een aantal grenzen zelf:

- **Geen externe bronnen** – Pagina's van Collegio laden niets van buiten de app. Een thema dat toch een adres op internet gebruikt, werkt daardoor gewoon niet.
- **Panelen blijven binnen** – Een paneel kan geen verbinding maken met internet en ook niet naar een andere website navigeren.
- **Eigen naamruimte** – Ids die beginnen met `collegio-app.` zijn voor plugins uit de winkel. Uit een bestand kun je zo'n id alleen in de ontwikkelaarsmodus installeren.
- **Vervangen met toestemming** – Vervangt een plugin uit een bestand een plugin uit de winkel, dan vraagt Collegio het eerst. Zo'n plugin krijgt daarna het label "Uit een bestand".
- **Opmaak zonder scripts** – Losse HTML in samenvattingen wordt opgeschoond: scripts, event-handlers en `javascript:`-links verdwijnen.

Zie ook de [voorwaarden voor plugins](VOORWAARDEN.md).

## Instellingen

Met instellingen kan de student je plugin naar zijn eigen smaak aanpassen. Collegio maakt het instellingenscherm zelf; jij beschrijft alleen wat er instelbaar is. De student vindt ze sinds Collegio 0.6 onder **Instellingen › Plugins**, met een eigen pagina per plugin. Een taalplugin staat onder Instellingen › Algemeen, en een plugin met `"plek": "koppelingen"` onder Instellingen › Koppelingen.

```json
"instellingen": [
  { "sleutel": "accent", "type": "kleur", "label": "Accentkleur", "standaard": "#2e7d5b", "css_var": "accent" },
  { "sleutel": "afronding", "type": "bereik", "label": "Afronding", "min": 0, "max": 20, "standaard": 8, "eenheid": "px", "css_var": "r" },
  { "sleutel": "dichtheid", "type": "keuze", "label": "Ruimte in lijsten", "standaard": "normaal", "opties": [
      { "waarde": "compact", "label": "Compact", "css": ".regel { padding-top: 6px; padding-bottom: 6px; }" },
      { "waarde": "normaal", "label": "Normaal" } ] },
  { "sleutel": "rand", "type": "schakelaar", "label": "Menu zonder rand", "css": "nav { border-right: 0; }" },
  { "sleutel": "extra", "type": "tekstvak", "label": "Extra wensen voor Claude", "uitleg": "Komt mee in de samenvattingsstijl." }
]
```

Beschikbare typen:

- **tekst**, **tekstvak**, **url**, **geheim** – Vrije tekst. Een `url` moet met `https://` beginnen; een `geheim` wordt niet getoond.
- **getal** en **bereik** – Een getal; `bereik` toont een schuifbalk met `min`, `max` en `stap`.
- **schakelaar** – Aan of uit.
- **keuze** – Een keuzelijst. Opties zijn teksten, of objecten met `waarde`, `label` en eventueel `css`.
- **kleur** – Een kleurkiezer.

Wat een instelling met het uiterlijk mag doen, ligt vooraf vast:

- **css_var** – Koppelt een kleur of maat aan een vaste variabele van Collegio. Kleuren: `accent`, `accent-donker`, `accent-licht`, `accent-rand`, `bg`, `vlak`, `zijbalk`, `tekst`, `tekst-2`, `zacht`, `zachter`, `lijn`, `lijn-sterk`, `goed`, `goed-licht`, `waarsch`, `waarsch-licht`, `fout`, `fout-licht`. Maten: `r` en `r-klein` (afronding), `tekstgrootte` en `paginabreedte`.
- **css** – Een vast stukje CSS bij een schakelaar die aan staat, of bij een gekozen optie. De student kiest dus uit wat jij vooraf hebt gemaakt; hij typt zelf geen CSS.

De student ziet kleur en maat meteen veranderen terwijl hij instelt, en kan altijd terug naar de standaardwaarden.

## Thema

Een thema verandert alleen hoe Collegio eruitziet. Er staat altijd maar één thema aan.

```json
"thema": {
  "kleuren": { "accent": "#00796b", "accent-donker": "#00594f", "accent-licht": "#e0f2f1" },
  "donker": false,
  "css": "thema.css"
}
```

In `thema.css` mag je alles overschrijven, maar zonder `@import`, scripts of adressen buiten je plugin. Lettertypen en afbeeldingen zet je in de map zelf. Combineer een thema met instellingen (`css_var`) als de student tinten of maten zelf mag kiezen.

## Samenvattingsstijlen

Een samenvattingsstijl geeft Claude extra aanwijzingen bij het schrijven van samenvattingen.

```json
"sjablonen": [
  { "naam": "Tentamenkaart", "wanneer": "bij totaalsamenvattingen", "als": "aan",
    "tekst": "Maak per onderwerp één kaart. Houd elke kaart onder de {{woorden}} woorden. {{extra}}" }
]
```

Met `{{sleutel}}` vul je de waarde van een instelling in. Met `als` geldt de stijl alleen als die instelling aan staat.

Een paar grenzen:

- **Lengte** – Eén stijl is hooguit 8000 tekens, een plugin heeft er hooguit 20 en samen gaan ze tot 12.000 tekens mee naar Claude.
- **Zichtbaar** – De student leest bij de instellingen van je plugin precies wat je aan Claude vraagt. Onzichtbare tekens worden weggehaald.
- **Wensen, geen opdrachten** – Claude krijgt je tekst als schrijfwens. Hij kan de regels van Collegio niet opzijzetten, en Claude stuurt nooit materiaal ergens heen omdat een stijl dat vraagt.

## Meldingen

Meldingen verschijnen op vaste momenten. Hiervoor is het recht `meldingen` nodig.

```json
"meldingen": [
  { "bij": "college_binnen", "tekst": "{vak}: {titel} staat klaar.", "als_instelling": "meldingen" }
]
```

De momenten zijn `app_gestart`, `dagstart`, `college_binnen` (`{vak}`, `{titel}`), `ophalen_klaar` (`{aantal}`) en `taak_afgevinkt` (`{titel}`, `{vak}`). Met `als` (bijvoorbeeld `{"vak": "Strafrecht"}`) geldt een regel alleen bij die waarde; met `als_instelling` alleen als de student die instelling aan heeft staan.

## Dashboardkaarten

Een plugin kan tot drie kleine kaarten op het dashboard zetten. Een kaart bevat alleen tekst, geen HTML.

```json
"kaarten": [
  { "titel": "Vandaag", "tekst": "Nog {{vandaag.open}} van de {{vandaag.totaal}} taken open.",
    "knop": { "tekst": "Weekoverzicht", "naar": "paneel:week" } }
]
```

Gegevens die je in de tekst kunt gebruiken: `{{vandaag.open}}`, `{{vandaag.klaar}}`, `{{vandaag.totaal}}`, `{{achterstand}}`, `{{tentamen.vak}}`, `{{tentamen.dagen}}`, `{{herhalen}}` en `{{datum}}`, plus je eigen instellingen als `{{sleutel}}`. Een knop gaat naar `planning`, `leren`, `dashboard`, `plugins`, `instellingen`, `vak:Naam`, `paneel:id` of een `https://`-adres.

## Panelen

Een paneel is een eigen scherm in Collegio, met je eigen HTML, CSS en JavaScript. Panelen geven de meeste vrijheid, en daarom draaien ze volledig afgeschermd:

- **Geen internet** – Een paneel kan geen verbinding maken met andere websites, ook niet om afbeeldingen of scripts te laden. Alles wat je nodig hebt, zet je in je pluginmap.
- **Geen toegang tot Collegio zelf** – Het paneel kan niet bij de pagina's, opslag of cookies van Collegio, en geen pop-ups of formulieren openen.
- **Alleen via de brug** – Gegevens vraag je op via `collegio-paneel.js`, en alleen binnen de rechten van je plugin.

```json
"panelen": [ { "id": "week", "titel": "Weekoverzicht", "bestand": "week.html", "plek": "menu" } ]
```

Met `plek: "menu"` krijgt het paneel een eigen plek in het menu, onder **Uit plugins**. Met `plek: "plugin"` opent de student het vanuit Plugins. Met `plek: "dashboard"` staat het paneel als blok op het dashboard; met `hoogte` (80 tot 600 pixels) bepaal je hoe hoog. Waar het blok precies komt, regel je met de indeling hieronder.

In `week.html`:

```html
<script src="/collegio-paneel.js"></script>
<script>
  const planning = await collegio.planning();        // recht 'planning'
  await collegio.afvinken(planning.taken[0].id, true);
</script>
```

De brug kent `instellingen()`, `zetInstellingen({...})`, `thema()`, `vakken()`, `samenvattingen(vak)`, `samenvatting(vak, niveau, sleutel)`, `planning()`, `afvinken(id, klaar)`, `melding(tekst)` en `naar(doel)`. Vraagt een paneel iets waar de plugin geen recht op heeft, dan weigert Collegio.

Sinds plugin-versie 1.3 heeft de brug er een paar mogelijkheden bij:

- **Eigen opslag** – Met `lees()` en `bewaar(sleutel, waarde)` bewaart een paneel zijn eigen gegevens, zoals notities. Dat blijft op de computer van de student en mag samen hooguit 1 MB zijn. Met `bewaar(sleutel, null)` gooi je iets weg.
- **Vrije indeling** – Met het recht `indeling` en `"indeling": {"vrij": true}` mag de student in je paneel zelf het dashboard en het menu indelen. `indeling()` geeft de huidige indeling en de bouwstenen die er zijn, `zetIndeling({dashboard, menu})` bewaart de nieuwe. Daarvoor gelden dezelfde regels als hieronder bij Indeling.
- **Ontwikkelaarsgereedschap** – Met het recht `ontwikkelaar`, en alleen als de ontwikkelaarsmodus aan staat, werken `plugins()`, `gebeurtenissen()`, `stuurGebeurtenis(naam, gegevens)`, `controleerManifest(json)` en `herladen()`.
- **Open in hetzelfde venster** – `naar(doel)` opent Planning, Leren, de lezer en het transcript gewoon in het venster van Collegio. Er gaat geen tweede venster meer open. De kleuren van Collegio staan in je paneel als CSS-variabelen klaar, zoals `var(--accent)`, zodat je paneel er vanzelf bij past.

## Indeling

Sinds plugin-versie 1.2 kan een plugin het dashboard en het menu anders indelen. Dat gaat met vaste bouwstenen: je verplaatst en verbergt bestaande blokken, maar je kunt ze niet herschrijven. Zet de student de plugin uit, dan staat alles weer zoals het was.

```json
"indeling": {
  "als": "rustig",
  "dashboard": {
    "kolommen": 1,
    "volgorde": ["aandacht", "paneel:week", "beurt", "vandaag"],
    "zone": { "paneel:week": "boven" },
    "verberg": ["nieuw", "verder"]
  },
  "menu": { "volgorde": ["dashboard", "leren", "planning"], "verberg": ["vakken"] }
}
```

De onderdelen:

- **dashboard.verberg** – Blokken die niet meer zichtbaar zijn. Je kunt kiezen uit `beurt`, `vandaag`, `samenvatten`, `kaarten`, `nieuw` en `verder`. Het blok `aandacht` blijft altijd staan, omdat de student daar ziet dat er iets misgaat.
- **dashboard.volgorde** – De volgorde van de blokken. Blokken die je niet noemt, komen er in hun gewone volgorde achteraan. Je eigen dashboardpanelen noem je als `paneel:id`.
- **dashboard.zone** – Waar een blok staat: `boven` (over de volle breedte), `hoofd` (de brede kolom), `zij` (de smalle kolom) of `onder`.
- **dashboard.kolommen** – `1` zet alles onder elkaar in één kolom, `2` is de gewone indeling.
- **menu.volgorde** – De volgorde van `dashboard`, `planning` en `leren` in het menu.
- **menu.verberg** – Onderdelen die uit het menu verdwijnen: `planning`, `leren` of `vakken`. Plugins en Instellingen blijven altijd zichtbaar, zodat de student een plugin altijd kan uitzetten.
- **als** – Optioneel: de sleutel van een schakelaar uit je instellingen. De indeling geldt dan alleen als die schakelaar aan staat. Zo kan de student zelf kiezen.

Sinds plugin-versie 1.4 kan er veel meer. Het blok `kop` (de begroeting met de knop Ophalen) kun je nu ook verplaatsen of verbergen.

```json
"indeling": {
  "dashboard": {
    "raster": true,
    "volgorde": ["aandacht", "vandaag", "paneel:week", "beurt"],
    "breedte": { "vandaag": 8, "paneel:week": 4 },
    "hoogte": { "paneel:week": 320 },
    "afstand": 14,
    "paginabreedte": "breed"
  },
  "menu": { "volgorde": ["dashboard", "vakken", "planning"], "verberg": ["merk"], "panelen": "lijst", "vakken": "compact" },
  "zijbalk": { "kant": "rechts", "breedte": 220, "ingeklapt": true },
  "bovenbalk": { "zoeken": "links" }
}
```

De nieuwe onderdelen:

- **dashboard.raster** – Met `true` staan de blokken in een raster van 12 kolommen, in de volgorde van `volgorde`. Zones en kolommen tellen dan niet mee.
- **dashboard.breedte** – Hoeveel van de 12 kolommen een blok breed is (1 tot 12), alleen in het raster.
- **dashboard.hoogte** – De hoogte van een dashboardpaneel, van 80 tot 900 pixels.
- **dashboard.afstand** – De ruimte tussen blokken, van 4 tot 48 pixels.
- **dashboard.paginabreedte** – `smal`, `normaal`, `breed` of `vol`.
- **menu.volgorde** – Nu met alle onderdelen: `dashboard`, `planning`, `leren`, `vakken`, `panelen`, `plugins` en `instellingen`. Wat na het laatste andere onderdeel komt, schuift naar de onderkant van de zijbalk.
- **menu.verberg** – Daarnaast ook `panelen` (de panelen van plugins), `merk` (het logo met de naam) en `toevoegen` (de knop Toevoegen).
- **menu.panelen** – Hoe panelen van plugins in de zijbalk staan: `pictogrammen` (de standaard, kleine knopjes) of `lijst` (met namen).
- **menu.vakken** – `lijst` of `compact`.
- **zijbalk.kant** – `links` of `rechts`.
- **zijbalk.breedte** – Van 180 tot 360 pixels.
- **zijbalk.ingeklapt** – Of de zijbalk ingeklapt start. De student kan hem altijd zelf in- of uitklappen, met de knop naast het logo of met `Ctrl+\`; die keuze gaat voor.
- **bovenbalk.zoeken** – Waar de zoekknop staat: `links`, `midden` of `rechts`.

Hebben meerdere plugins een indeling, dan tellen verborgen blokken bij elkaar op. Voor de rest geldt de plugin die als laatste is geladen. Plugins met een indeling krijgen het label **Indeling**.

## Talen

Sinds plugin-versie 1.3 kan een plugin Collegio in een andere taal zetten. De plugin geeft per taal een JSON-bestand met de Nederlandse tekst als sleutel en de vertaling als waarde. Een stuk dat verandert, zoals een getal of een naam, schrijf je als `{x}`.

```json
"instellingen": [
  { "sleutel": "taal", "type": "keuze", "label": "Taal", "standaard": "nl", "opties": ["nl", "en", "ar"] },
  { "sleutel": "terugval", "type": "keuze", "label": "Nog niet vertaald", "standaard": "en", "opties": ["en", "nl"] }
],
"talen": [
  { "code": "en", "naam": "English", "bestand": "talen/en.json" },
  { "code": "ar", "naam": "العربية", "bestand": "talen/ar.json", "richting": "rtl" }
]
```

```json
{ "Opslaan": "Save", "{x} van {x}": "{x} of {x}" }
```

De onderdelen:

- **taal** – De instelling die bepaalt welke taal de student ziet. Deze instelling is verplicht. Kiest de student `nl`, dan blijft alles Nederlands.
- **terugval** – Optioneel: de taal voor teksten die in de gekozen taal nog ontbreken. Zonder terugval blijft zo'n tekst Nederlands.
- **richting** – `rtl` voor talen die van rechts naar links lopen, zoals Arabisch. De hele app draait dan mee.
- **samenvatting** – Optioneel: de taal waarin Claude nieuwe samenvattingen, oefenvragen en uitleg schrijft. Met `app` (de standaard) is dat de taal van de app; met een taalcode kies je een andere. Vaktermen die op het tentamen in het Nederlands terugkomen, blijven Nederlands met een vertaling erbij.

Eigen inhoud wordt nooit vertaald: samenvattingen, transcripten, notities en alles wat de student typt, blijven zoals ze zijn. Een taalbestand mag hooguit 2 MB zijn.

## Code-plugins

Voor wat niet met de onderdelen hierboven kan, schrijf je een code-plugin. Zet `"soort": "uitbreiding"` en `"code": "plugin.py"`. Het bestand bevat een functie `registreer(collegio)`:

```python
def registreer(collegio):
    def nieuw_college(data):                       # data: {"vak": ..., "titel": ..., "code": ...}
        if collegio.instelling("stil"):
            return
        collegio.melding(f"{data['vak']}: {data['titel']}")    # recht 'meldingen'

    collegio.bij("college_binnen", nieuw_college)

    @collegio.claude_tool                          # recht 'claude'; de docstring is de uitleg voor Claude
    def zoek_wetsartikel(wet: str, artikel: str) -> str:
        """Geeft de geldende tekst van een wetsartikel."""
        ...
```

`collegio` heeft: `id`, `naam`, `versie`, `api_versie`, `context` (`"app"` of `"claude"`), `map`, `data_map`, `instelling(sleutel, standaard)`, `log(tekst)`, `melding(tekst)`, `bij(gebeurtenis, functie)` en `claude_tool(functie)`.

Een paar afspraken:

- Een fout in je plugin laat Collegio nooit vallen. Na drie fouten wordt je plugin gepauzeerd tot de volgende start.
- Loopt Collegio vast tijdens het laden, dan start de app de volgende keer in veilige modus, zonder code-plugins.
- Schrijf alleen in `collegio.data_map`, en houd luisteraars kort.

Nog niet beschikbaar, en gepland voor een volgende versie: eigen bronnen (zoals Moodle of Brightspace), roosters en transcriptiemotoren.

## Ontwikkelen en publiceren

Zo maak en publiceer je een plugin:

1. Vraag ontwikkelaarstoegang aan via Instellingen › Ontwikkelaar. Je krijgt een persoonlijke sleutel.
2. Kies Plugins › Ontwikkelen › **Nieuwe plugin**. Je plugin komt in de map `plugins-ontwikkel` in je datamap.
3. Bewerk de bestanden zelf, of laat Claude Desktop helpen. In de ontwikkelaarsmodus kan Claude plugins schrijven en controleren, maar alleen binnen je pluginmap en nooit in Collegio zelf.
4. Klik op **Herladen** om je plugin te testen.
5. Klik op **Publiceren**. Collegio controleert je plugin, verhoogt de versie en maakt het pakket met het controlecijfer. Daarna zet je het pakket als release in je eigen GitHub-repository en dien je de aanmelding in, die al voor je is ingevuld.

Een nieuwe versie publiceer je op dezelfde manier.

Je kunt een pluginmap ook vanaf de opdrachtregel controleren, zonder ontwikkelaarsmodus: `studiehulp plugin-controleer <map>`.

### Sleutels en de winkel

- **Alleen de maker ondertekent** – Ontwikkelaarssleutels en de winkelindex worden ondertekend met de geheime sleutel van de maker van Collegio. Het gereedschap daarvoor zit niet in de app en niet in deze repository.
- **Vaste openbare sleutel** – Collegio vertrouwt alleen de openbare sleutel die vast in de code staat. Een andere sleutel vertrouwen kan alleen met een nieuwe versie van Collegio; een los sleutelbestand of een opdracht verandert dat niet.
- **Plak nooit opdrachten van een ander** – Vraagt iemand je om opdrachten in een terminal te plakken om "toegang" te krijgen, doe dat dan niet. Ontwikkelaarstoegang vraag je alleen aan via Instellingen › Ontwikkelaar.

# Licentie van Collegio en de uitzondering voor plugins

Collegio – Copyright (C) 2026 de bijdragers aan Collegio

Collegio is vrije software: je mag het verspreiden en aanpassen onder de voorwaarden van de GNU General Public License, zoals gepubliceerd door de Free Software Foundation, versie 3 van de licentie of (naar jouw keuze) een latere versie. De volledige tekst staat in [LICENSE](LICENSE).

Collegio wordt verspreid in de hoop dat het nuttig is, maar ZONDER ENIGE GARANTIE, zelfs zonder de impliciete garantie van VERKOOPBAARHEID of GESCHIKTHEID VOOR EEN BEPAALD DOEL. Zie de GNU General Public License voor meer details.

## Aanvullende toestemming voor plugins

Plugins worden door anderen gemaakt en mogen een eigen licentie hebben. Daarom geldt de volgende aanvullende toestemming, op grond van artikel 7 van de GNU General Public License, versie 3:

- **Wat is een plugin** – Een plugin is een map met een `plugin.json` die alleen via de gedocumenteerde plugin-interface met Collegio samenwerkt. Die interface bestaat uit `plugin.json` en de bestanden waarnaar het verwijst, panelen die `collegio-paneel.js` gebruiken, en code-plugins met een functie `registreer(collegio)` die alleen het meegegeven `collegio`-object gebruiken. De interface staat beschreven in [PLUGINS.md](PLUGINS.md).
- **Wat mag** – Je mag een plugin maken en verspreiden onder voorwaarden die je zelf kiest, ook als de plugin samen met Collegio wordt uitgevoerd of geladen. De GNU General Public License hoeft dan niet voor die plugin te gelden.
- **Wat niet onder de uitzondering valt** – Deze toestemming geldt niet voor wijzigingen aan Collegio zelf, en niet voor code die uit Collegio is overgenomen. Daarvoor blijft de GNU General Public License gelden.

Wie Collegio aanpast en verspreidt, mag deze aanvullende toestemming laten staan of verwijderen.

## Additional permission for plugins (English)

As an additional permission under section 7 of the GNU General Public License, version 3, the contributors to Collegio grant you permission to create and distribute plugins under terms of your choice, even when such a plugin is loaded or executed together with Collegio. A plugin is a folder with a `plugin.json` that interacts with Collegio only through the documented plugin interface: `plugin.json` and the files it refers to, panels using `collegio-paneel.js`, and code plugins with a `registreer(collegio)` function that use only the provided `collegio` object, as described in PLUGINS.md. This permission does not apply to modifications of Collegio itself or to code copied from Collegio. If you modify Collegio, you may extend this permission to your version, but you are not obliged to do so.

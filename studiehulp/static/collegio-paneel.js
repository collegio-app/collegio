/* Collegio-paneel: de brug tussen een plugin-paneel en Collegio.
   Gebruik in je paneel:  <script src="/collegio-paneel.js"></script>
   const vakken = await collegio.vakken();
   Alles gaat via Collegio, en alleen binnen de rechten van je plugin. */
(function () {
  let teller = 0;
  const wacht = new Map();
  window.addEventListener("message", e => {
    if (e.source !== window.parent) return;
    const d = e.data || {};
    if (d.collegio !== "antwoord" || !wacht.has(d.id)) return;
    const { klaar, fout } = wacht.get(d.id); wacht.delete(d.id);
    d.fout ? fout(new Error(d.fout)) : klaar(d.waarde);
  });
  function vraag(methode, ...args) {
    return new Promise((klaar, fout) => {
      const id = ++teller; wacht.set(id, { klaar, fout });
      window.parent.postMessage({ collegio: "vraag", id, methode, args }, "*");
      setTimeout(() => { if (wacht.has(id)) { wacht.delete(id); fout(new Error("Geen antwoord van Collegio")); } }, 15000);
    });
  }
  const m = n => (...a) => vraag(n, ...a);
  window.collegio = {
    vraag,
    instellingen: m("instellingen"),          // je eigen instellingen (met standaardwaarden)
    zetInstellingen: m("zetInstellingen"),    // {sleutel: waarde}; gecontroleerd zoals in plugin.json beschreven
    thema: m("thema"),                        // de huidige kleuren, zodat je paneel bij Collegio past
    vakken: m("vakken"),                      // recht: bestanden_lezen
    samenvattingen: m("samenvattingen"),      // (vak) — recht: bestanden_lezen
    samenvatting: m("samenvatting"),          // (vak, niveau, sleutel) -> markdown — recht: bestanden_lezen
    planning: m("planning"),                  // recht: planning
    afvinken: m("afvinken"),                  // (taakId, klaar) — recht: planning
    melding: m("melding"),                    // (tekst) — recht: meldingen
    naar: m("naar"),                          // ("planning" | "leren" | "dashboard" | "vak:Naam")
    // vanaf plugin-versie 1.3
    lees: m("lees"),                          // (sleutel) -> waarde; zonder sleutel: alles. Eigen opslag, alleen op deze computer
    bewaar: m("bewaar"),                      // (sleutel, waarde); waarde null wist. Max. 1 MB per plugin
    indeling: m("indeling"),                  // recht: indeling — huidige indeling en de bouwstenen
    zetIndeling: m("zetIndeling"),            // ({dashboard, menu}) — recht: indeling, alleen met "indeling": {"vrij": true}
    plugins: m("plugins"),                    // recht: ontwikkelaar — alle plugins met fouten en laadfouten
    gebeurtenissen: m("gebeurtenissen"),      // recht: ontwikkelaar — de laatste gebeurtenissen
    stuurGebeurtenis: m("stuurGebeurtenis"),  // (naam, data) — recht: ontwikkelaar — om meldingsregels te testen
    controleerManifest: m("controleerManifest"), // (tekst van plugin.json) — recht: ontwikkelaar
    herladen: m("herladen"),                  // recht: ontwikkelaar — plugins opnieuw laden
  };
  // Kleuren van Collegio meteen als CSS-variabelen beschikbaar maken
  vraag("thema").then(t => { for (const [k, v] of Object.entries(t || {})) document.documentElement.style.setProperty("--" + k, v); }).catch(() => {});
})();

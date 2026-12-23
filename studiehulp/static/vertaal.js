/* Vertaallaag van Collegio. Doet niets, tenzij een taalplugin een andere taal dan Nederlands heeft gekozen.
   Vertaalt teksten in beeld (en title, placeholder en aria-label) op basis van de teksten uit de plugin.
   {x} in een tekst staat voor een stuk dat verandert, zoals een getal of een naam.
   Eigen inhoud (samenvattingen, transcripten, notities) blijft onvertaald: alles binnen translate="no",
   invoervelden en bewerkbare tekst wordt overgeslagen. GPL-3.0-or-later. */
(function () {
  const ATTR = ["title", "placeholder", "aria-label"];
  let exact = null, patronen = [];
  const norm = s => s.replace(/\s+/g, " ").trim();
  const ontsnap = s => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  // Datums volgen de gekozen taal. De vorige keuze staat al klaar voordat de pagina iets tekent.
  try { window.collegioLocale = localStorage.getItem("collegio-locale") || "nl-NL"; } catch { window.collegioLocale = "nl-NL"; }

  function vertaal(tekst) {
    const kern = norm(tekst);
    if (!kern || kern.length > 400 || !/[A-Za-zÀ-ÿ]/.test(kern)) return null;
    let uit = exact.get(kern);
    if (uit === undefined) {
      for (const [re, doel] of patronen) {
        const m = kern.match(re);
        if (m) { let i = 1; uit = doel.replace(/\{x\}/g, () => m[i++] ?? ""); break; }
      }
    }
    if (uit === undefined || uit === kern) return null;
    const voor = tekst.match(/^\s*/)[0], na = tekst.match(/\s*$/)[0];   // spaties rondom bewaren
    return voor + uit + na;
  }
  function overslaan(el) {
    return !el || el.closest?.('[translate="no"], script, style, textarea, code, pre, [contenteditable="true"], .geen-vertaling');
  }
  function knoop(n) {
    if (n.nodeType === 3) {
      if (overslaan(n.parentElement)) return;
      const v = vertaal(n.nodeValue); if (v !== null) n.nodeValue = v;
    } else if (n.nodeType === 1) {
      if (overslaan(n)) return;
      for (const a of ATTR) if (n.hasAttribute(a)) { const v = vertaal(n.getAttribute(a)); if (v !== null) n.setAttribute(a, v); }
      if (n.tagName === "INPUT" && /^(button|submit)$/i.test(n.type) && n.value) { const v = vertaal(n.value); if (v !== null) n.value = v; }
      const w = document.createTreeWalker(n, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
      let k = w.nextNode();
      while (k) {
        if (k.nodeType === 1 && overslaan(k)) { k = volgendeBuiten(w, k); continue; }
        if (k.nodeType === 3) { const v = vertaal(k.nodeValue); if (v !== null) k.nodeValue = v; }
        else for (const a of ATTR) if (k.hasAttribute(a)) { const v = vertaal(k.getAttribute(a)); if (v !== null) k.setAttribute(a, v); }
        k = w.nextNode();
      }
    }
  }
  function volgendeBuiten(w, el) {   // sla de hele deelboom over
    let k = el;
    while (k && !k.nextSibling) { k = k.parentNode; if (!k || k === w.root) return null; }
    if (!k) return null;
    w.currentNode = k.nextSibling; return w.currentNode;
  }
  function start(d) {
    if (!d || !d.teksten || d.code === "nl") return;
    exact = new Map(); patronen = [];
    for (const [nl, doel] of Object.entries(d.teksten)) {
      const k = norm(nl);
      if (k.includes("{x}")) patronen.push([new RegExp("^" + k.split("{x}").map(ontsnap).join("(.+?)") + "$"), doel]);
      else exact.set(k, doel);
    }
    patronen.sort((a, b) => b[0].source.length - a[0].source.length);   // specifiekste patroon eerst
    document.documentElement.lang = d.code;
    document.documentElement.dir = d.richting === "rtl" ? "rtl" : "ltr";
    document.title = vertaal(document.title) ?? document.title;
    knoop(document.body);
    let wacht = new Set(), gepland = false;
    const verwerk = () => { gepland = false; const lijst = [...wacht]; wacht = new Set(); waarnemer.disconnect(); lijst.forEach(knoop); kijk(); };
    const waarnemer = new MutationObserver(ms => {
      for (const m of ms) {
        if (m.type === "characterData") wacht.add(m.target);
        else if (m.type === "attributes") wacht.add(m.target);
        else m.addedNodes.forEach(n => wacht.add(n));
      }
      if (!gepland) { gepland = true; requestAnimationFrame(verwerk); }
    });
    const kijk = () => waarnemer.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTR });
    kijk();
    window.collegioVertaal = vertaal;
  }
  const laad = () => fetch("/api/vertaling").then(r => r.ok ? r.json() : null).then(d => {
    const loc = d && d.code && d.code !== "nl" ? d.code : "nl-NL";
    window.collegioLocale = loc;
    try { localStorage.setItem("collegio-locale", loc); } catch {}
    start(d);
  }).catch(() => {});
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", laad); else laad();
})();

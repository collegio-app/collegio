"""Opmaak uit samenvattingen veilig maken voordat een pagina hem toont.

Samenvattingen zijn Markdown, geschreven door Claude, door de student of door een klasgenoot. Markdown laat losse HTML toe,
en daarmee ook scripts (<img onerror=...>) en javascript:-links. Dit houdt alleen gewone opmaak over; alles anders wordt
tekst of verdwijnt. Alleen de standaardbibliotheek, zodat er bij het bijwerken niets extra's geïnstalleerd hoeft te worden.
"""
from __future__ import annotations

from html import escape
from html.parser import HTMLParser

TOEGESTAAN = {
    "p", "br", "hr", "h1", "h2", "h3", "h4", "h5", "h6", "ul", "ol", "li", "strong", "b", "em", "i", "u", "s", "del",
    "code", "pre", "blockquote", "table", "thead", "tbody", "tfoot", "tr", "th", "td", "a", "img", "span", "mark",
    "sup", "sub", "small", "details", "summary", "div", "dl", "dt", "dd", "kbd", "abbr", "caption",
}
LEEG = {"br", "hr", "img"}
WEG_MET_INHOUD = {"script", "style", "iframe", "object", "embed", "template", "noscript", "svg", "math", "form",
                  "textarea", "select", "button", "input", "link", "meta", "base", "frame", "frameset"}
ATTRIBUTEN = {"*": {"title", "class", "id"}, "a": {"href"}, "img": {"src", "alt", "width", "height"},
              "th": {"align", "style"}, "td": {"align", "style"}, "ol": {"start"}, "abbr": {"title"}}


def _veilige_url(u: str) -> bool:
    u = "".join(ch for ch in u.strip() if ch > " ").lower()   # 'java\tscript:' en dergelijke
    if u.startswith("//"):
        return False
    if ":" not in u.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]:
        return True                     # relatief: #kop, /api/..., pagina.html
    return u.startswith(("http:", "https:", "mailto:"))


class _Zuiveraar(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.uit: list[str] = []
        self.weg = 0                    # diepte binnen een tag waarvan ook de inhoud weg moet
        self.open: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in WEG_MET_INHOUD:
            if tag not in LEEG:
                self.weg += 1
            return
        if self.weg or tag not in TOEGESTAAN:
            return
        mag = ATTRIBUTEN["*"] | ATTRIBUTEN.get(tag, set())
        delen = [tag]
        for k, v in attrs:
            k = (k or "").lower()
            if k not in mag or v is None:
                continue
            if k in ("href", "src") and not _veilige_url(v):
                continue
            if k == "style" and not all(x.strip().lower().startswith("text-align") for x in v.split(";") if x.strip()):
                continue
            delen.append(f'{k}="{escape(v, quote=True)}"')
        if tag == "a":
            delen.append('rel="noopener noreferrer"')
        self.uit.append("<" + " ".join(delen) + ">")
        if tag not in LEEG:
            self.open.append(tag)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in LEEG and self.open and self.open[-1] == tag:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if tag in WEG_MET_INHOUD:
            self.weg = max(0, self.weg - 1)
            return
        if self.weg or tag not in TOEGESTAAN or tag in LEEG or tag not in self.open:
            return
        while self.open:                # sluit ook wat er tussenin nog open stond
            t = self.open.pop()
            self.uit.append(f"</{t}>")
            if t == tag:
                break

    def handle_data(self, data):
        if not self.weg:
            self.uit.append(escape(data, quote=False))

    def handle_comment(self, data):    # <!-- --> gebruiken we als scheiding; het commentaar zelf hoeft niet mee
        pass

    def handle_decl(self, decl):
        pass

    def handle_pi(self, data):
        pass

    def unknown_decl(self, data):
        pass


def schoon_html(html: str) -> str:
    z = _Zuiveraar()
    z.feed(html)
    z.close()
    return "".join(z.uit) + "".join(f"</{t}>" for t in reversed(z.open))


# ------------------------------------------------------------------ mappen en bestandsnamen
import re as _re
from pathlib import Path as _Path

_VERBODEN_TEKENS = _re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f]')
_WINDOWS_GERESERVEERD = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


def mapnaam(tekst: str, max_lengte: int = 100) -> str:
    """Een naam die veilig als één map- of bestandsnaam kan dienen (bijv. een vak). Anders ValueError.

    Haalt scheidingstekens en stuurtekens weg, en weigert namen die Windows anders opvat: '.', '..', alleen
    puntjes, eindigend op een punt of spatie (Windows knipt die weg), en apparaatnamen zoals CON of NUL.
    """
    t = _VERBODEN_TEKENS.sub("", str(tekst or ""))
    t = " ".join(t.split())[:max_lengte].rstrip(". ").strip()
    if not t or set(t) <= {"."}:
        raise ValueError("Deze naam kan niet als mapnaam dienen. Gebruik letters of cijfers.")
    if t.split(".")[0].strip().upper() in _WINDOWS_GERESERVEERD:
        raise ValueError(f"'{t}' is een gereserveerde naam in Windows. Kies een andere naam.")
    return t


def binnen(map_: _Path, doel: _Path) -> bool:
    """Of doel, na het oplossen van '..' en snelkoppelingen, echt binnen map_ ligt."""
    try:
        _Path(doel).resolve().relative_to(_Path(map_).resolve())
        return True
    except ValueError:
        return False


def onder(map_: _Path, *delen: str) -> _Path:
    """map_ / delen..., maar alleen als het resultaat binnen map_ blijft. Anders ValueError."""
    for d in delen:                     # elk deel is één gewone naam, op elk platform ('..\\..' telt op Windows ook)
        d = str(d)
        if not d.strip(". ") or "/" in d or "\\" in d or _re.search(r"[\x00-\x1f]", d) or d.rstrip(". ") != d.rstrip():
            raise ValueError("Dit pad valt buiten de map van Collegio en wordt geweigerd.")
    doel = _Path(map_).joinpath(*[str(d) for d in delen])
    if not binnen(map_, doel) or _Path(doel).resolve() == _Path(map_).resolve() and delen:
        raise ValueError("Dit pad valt buiten de map van Collegio en wordt geweigerd.")
    return doel

"""Koppelt stukken transcript aan slides.

Methode: het transcript wordt in blokken van ~15 s verdeeld (en altijd gesplitst bij een pauze).
Voor elk blok en elke slide wordt een TF-IDF-gelijkenis berekend. Daarna zoekt dynamisch
programmeren de beste route door de slides: blijven kost niets, naar een latere slide gaan kost
een klein beetje (overslaan mag, docenten slaan vaak slides over), terug naar een eerdere slide
kost iets meer (komt voor, maar minder vaak). Handmatige correcties ('ankers') zetten een blok
vast op een slide; de rest van de route past zich daar omheen aan.

Afgesteld op 15 echte colleges: ~65% van de herkenningspunten valt binnen één slide van de
goede slide, tegen 56% met de oude methode (45 s-blokken, alleen vooruit, alle decks samen).
"""

from __future__ import annotations

import math
import re
from collections import Counter

STOPWOORDEN = set("""
aan af al alle alles als also altijd andere ben bij daar dan dat de der deze die dit doch doen door
dus een eens en er ge geen geweest haar had heb hebben heeft hem het hier hij hoe hun iemand iets ik
in is ja je kan kon kunnen maar me meer men met mij mijn moet na naar niet niets nog nu of om omdat
ons ook op over reeds te tegen toch toen tot u uit uw van veel voor want waren was wat we wel werd
wezen wie wij wil worden wordt zal ze zei zelf zich zij zijn zo zonder zou eigenlijk gewoon even
heel echt nou natuurlijk zeg zeggen gaan gaat goed dingen ding keer namelijk soort beetje
""".split())

_WOORD = re.compile(r"[a-zà-ÿ0-9:]{3,}")


def tokens(tekst: str) -> list[str]:
    uit = []
    for w in _WOORD.findall(tekst.lower()):
        if w in STOPWOORDEN:
            continue
        # Heel grove stam: meervouden en verbuigingen gelijktrekken.
        for suffix in ("heden", "ingen", "en", "es", "e", "s"):
            if len(w) > len(suffix) + 3 and w.endswith(suffix):
                w = w[: -len(suffix)]
                break
        uit.append(w)
    return uit


def _tfidf(documenten: list[list[str]]) -> list[dict[str, float]]:
    df: Counter[str] = Counter()
    for d in documenten:
        df.update(set(d))
    n = len(documenten)
    vectoren = []
    for d in documenten:
        tf = Counter(d)
        v = {w: (1 + math.log(c)) * math.log((n + 1) / (df[w] + 0.5)) for w, c in tf.items()}
        norm = math.sqrt(sum(x * x for x in v.values())) or 1.0
        vectoren.append({w: x / norm for w, x in v.items()})
    return vectoren


def _cos(a: dict[str, float], b: dict[str, float]) -> float:
    if len(a) > len(b):
        a, b = b, a
    return sum(x * b.get(w, 0.0) for w, x in a.items())


BLOK_SECONDEN = 15
PAUZE_SECONDEN = 40


def lijn_uit(blok_teksten: list[str], slide_teksten: list[str], p_vooruit: float = 0.03, p_terug: float = 0.05,
             vast: dict[int, int] | None = None) -> list[tuple[int, float]]:
    """Geeft per blok (index van slide, gelijkenisscore).

    vast: {blokindex: slide-index} voor handmatige ankers; die blokken krijgen verplicht die slide.
    Kosten hangen niet af van hoe ver je springt, dus de overgang is O(n·m) via prefix-/suffixmaxima.
    """
    n, m = len(blok_teksten), len(slide_teksten)
    if n == 0 or m == 0:
        return []
    vast = vast or {}
    vec = _tfidf([tokens(t) for t in slide_teksten] + [tokens(t) for t in blok_teksten])
    sv, bv = vec[:m], vec[m:]
    score = [[_cos(bv[i], sv[j]) for j in range(m)] for i in range(n)]

    NEG = float("-inf")

    def winst(i: int, j: int) -> float:
        if i in vast:
            return 0.0 if vast[i] == j else NEG
        return score[i][j]

    dp = [[NEG] * m for _ in range(n)]
    terug = [[0] * m for _ in range(n)]
    dp[0] = [winst(0, j) for j in range(m)]
    for i in range(1, n):
        vorige = dp[i - 1]
        # links[j] = beste (waarde, k) met k < j ; rechts[j] = beste met k > j
        links = [(NEG, 0)] * m
        beste = (NEG, 0)
        for j in range(m):
            links[j] = beste
            if vorige[j] > beste[0]:
                beste = (vorige[j], j)
        rechts = [(NEG, 0)] * m
        beste = (NEG, 0)
        for j in range(m - 1, -1, -1):
            rechts[j] = beste
            if vorige[j] > beste[0]:
                beste = (vorige[j], j)
        for j in range(m):
            w = winst(i, j)
            if w == NEG:
                continue
            kandidaten = ((vorige[j], j), (links[j][0] - p_vooruit, links[j][1]), (rechts[j][0] - p_terug, rechts[j][1]))
            v, k = max(kandidaten, key=lambda x: x[0])
            if v == NEG:
                continue
            dp[i][j], terug[i][j] = v + w, k

    j = max(range(m), key=lambda k: dp[n - 1][k])
    route = [0] * n
    for i in range(n - 1, -1, -1):
        route[i] = j
        j = terug[i][j]
    return [(route[i], score[i][route[i]]) for i in range(n)]


def maak_blokken(segmenten: list[tuple[int, float, float, str]], blok_seconden: int = BLOK_SECONDEN,
                 pauze: float = PAUZE_SECONDEN) -> list[tuple[list[int], str]]:
    """Groepeert (id, start, eind, tekst) tot blokken van ongeveer blok_seconden; een pauze start altijd een nieuw blok."""
    blokken: list[tuple[list[int], str]] = []
    ids: list[int] = []
    teksten: list[str] = []
    blok_start = vorige_eind = None
    for sid, start, eind, tekst in segmenten:
        if ids and ((eind - blok_start >= blok_seconden) or (start - vorige_eind > pauze)):
            blokken.append((ids, " ".join(teksten)))
            ids, teksten = [], []
        if not ids:
            blok_start = start
        ids.append(sid)
        teksten.append(tekst)
        vorige_eind = eind
    if ids:
        blokken.append((ids, " ".join(teksten)))
    return blokken

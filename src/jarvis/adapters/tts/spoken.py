"""Spanish text as it is said aloud, for the cloned voice.

Measured on the owner's profile (2026-12-11, two takes each, transcribed back with Whisper): the model read
"2,5 GB" as "2.35" and as a made-up word, and read "dos coma cinco gigas" correctly both times. So figures,
clock times and units are written out before synthesis. Text without digits is returned unchanged.
"""

from __future__ import annotations

import re

_SMALL = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis "
          "diecisiete dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco "
          "veintiséis veintisiete veintiocho veintinueve").split()
_TENS = "treinta cuarenta cincuenta sesenta setenta ochenta noventa".split()
_HUNDREDS = "ciento doscientos trescientos cuatrocientos quinientos seiscientos setecientos ochocientos novecientos".split()
# shortcut: only the units Jarvis's own answers use; add one here when a tool starts reporting another.
_UNITS = {"%": "por ciento", "GB": "gigas", "MB": "megas", "TB": "teras", "KB": "kas", "°C": "grados", "ºC": "grados",
          "ms": "milisegundos", "GHz": "gigahercios", "MHz": "megahercios", "fps": "fotogramas por segundo"}
_LIMIT = 1_000_000  # longer runs of digits are identifiers or phone numbers, not quantities


def number_words(n: int) -> str:
    """Cardinal number in words, 0 to 999 999."""
    if n < 30:
        return _SMALL[n]
    if n < 100:
        tens, unit = divmod(n, 10)
        return _TENS[tens - 3] + (f" y {_SMALL[unit]}" if unit else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        return "cien" if n == 100 else _HUNDREDS[hundreds - 1] + (f" {number_words(rest)}" if rest else "")
    thousands, rest = divmod(n, 1000)
    head = "mil" if thousands == 1 else f"{_short(number_words(thousands))} mil"
    return head + (f" {number_words(rest)}" if rest else "")


def _short(words: str) -> str:
    """"uno" before what it counts: "veintiún mil", "setenta y un grados"."""
    return re.sub(r"veintiuno$", "veintiún", re.sub(r"\buno$", "un", words))


def _clock(match: re.Match) -> str:
    hour, minute = int(match[1]), int(match[2])
    said = {1: "una", 21: "veintiuna"}.get(hour, number_words(hour))
    return said + {0: " en punto", 15: " y cuarto", 30: " y media"}.get(minute, f" y {number_words(minute)}")


def _quantity(match: re.Match) -> str:
    whole, decimals, unit, follows = match[1].replace(".", ""), match[2], match[3], match[4]
    if len(whole) > 6 or int(whole) >= _LIMIT:
        return match[0]
    said = number_words(int(whole))
    if decimals:
        # "coma cero cinco" keeps the zeros that "coma cinco" would lose.
        said += " coma " + (number_words(int(decimals)) if len(decimals) <= 2 and decimals[0] != "0"
                            else " ".join(_SMALL[int(d)] for d in decimals))
    elif (unit and unit != "%") or (follows and follows.lower() not in _NOT_COUNTED):
        said = _short(said)
    return said + (f" {_UNITS[unit]}" if unit else "") + (f" {follows}" if follows else "")


_NOT_COUNTED = {"por", "y", "o", "de", "a", "en", "con", "coma", "que"}
_CLOCK = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_QUANTITY = re.compile(
    r"(?<![\w.,])(\d{1,3}(?:\.\d{3})+|\d+)(?:[.,](\d+))?(?![.,]?\d)"  # not part of an address or a version
    r"(?:\s?(" + "|".join(re.escape(u) for u in sorted(_UNITS, key=len, reverse=True)) + r")(?![A-Za-zÀ-ÿ]))?"
    r"(?:\s([A-Za-zÀ-ÿ]+))?"
)


def spoken(text: str) -> str:
    """*text* with clock times, quantities and units written out in Spanish."""
    if not any(c.isdigit() for c in text):
        return text
    return _QUANTITY.sub(_quantity, _CLOCK.sub(_clock, text))

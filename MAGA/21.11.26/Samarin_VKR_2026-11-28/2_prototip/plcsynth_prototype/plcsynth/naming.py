"""Имена переменных и экземпляров: допустимые идентификаторы IEC 61131-3 без коллизий."""
from __future__ import annotations

import re

_TRANSLIT = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "e", "ж": "zh", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r",
    "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh",
    "щ": "sch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu", "я": "ya",
}

RESERVED = frozenset("""
PROGRAM END_PROGRAM FUNCTION_BLOCK END_FUNCTION_BLOCK FUNCTION END_FUNCTION VAR VAR_INPUT
VAR_OUTPUT VAR_IN_OUT VAR_GLOBAL VAR_EXTERNAL VAR_TEMP END_VAR CONSTANT RETAIN NON_RETAIN AT
IF THEN ELSIF ELSE END_IF CASE OF END_CASE FOR TO BY DO END_FOR WHILE END_WHILE REPEAT UNTIL
END_REPEAT RETURN EXIT AND OR XOR NOT MOD TRUE FALSE CONFIGURATION END_CONFIGURATION RESOURCE
ON END_RESOURCE TASK WITH TYPE END_TYPE STRUCT END_STRUCT ARRAY STRING WSTRING
BOOL SINT INT DINT LINT USINT UINT UDINT ULINT BYTE WORD DWORD LWORD REAL LREAL TIME DATE
TON TOF TP R_TRIG F_TRIG CTU CTD CTUD SR RS LIMIT MIN MAX ABS SEL MUX TRUNC MAIN
""".split())


def translit(s: str) -> str:
    out = []
    for ch in s:
        low = ch.lower()
        if low in _TRANSLIT:
            t = _TRANSLIT[low]
            out.append(t.upper() if ch != low and t else t)
        else:
            out.append(ch)
    return "".join(out)


def sanitize(tag: str) -> str:
    """Тег устройства -> идентификатор IEC: латиница, цифры, одиночные подчёркивания, не с цифры."""
    s = translit(tag)
    s = re.sub(r"[^A-Za-z0-9_]", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    if not s:
        s = "X"
    if s[0].isdigit():
        s = "D" + s
    if s.upper() in RESERVED:
        s = "D_" + s
    return s


class NameRegistry:
    """Выдаёт уникальные (без учёта регистра) имена в пространстве одной программы."""

    def __init__(self, reserved: set[str] | frozenset = frozenset()):
        self._used = {r.upper() for r in RESERVED} | {r.upper() for r in reserved}

    def reserve(self, name: str) -> None:
        self._used.add(name.upper())

    def taken(self, name: str) -> bool:
        return name.upper() in self._used

    def unique(self, base: str) -> str:
        name = sanitize(base)
        candidate = name
        k = 2
        while candidate.upper() in self._used:
            candidate = f"{name}_{k}"
            k += 1
        self._used.add(candidate.upper())
        return candidate

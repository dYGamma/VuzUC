"""Лексический анализатор подмножества языка ST (IEC 61131-3).

Поддерживаются: идентификаторы и ключевые слова (без учёта регистра),
целые и вещественные литералы, литералы времени (T#2s, TIME#1m30s, T#250ms),
типизированные литералы (INT#5, REAL#1.5), прямые адреса (%IX0.0, %QW1),
комментарии (* ... *) и // ..., операторы ST.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["Token", "STSyntaxError", "tokenize", "parse_time_ms", "KEYWORDS",
           "INT_TYPE_NAMES", "REAL_TYPE_NAMES"]


class STSyntaxError(Exception):
    """Синтаксическая ошибка в тексте ST."""

    def __init__(self, message: str, line: int = 0, col: int = 0):
        where = f"строка {line}, позиция {col}: " if line else ""
        super().__init__(where + message)
        self.message = message
        self.line = line
        self.col = col


KEYWORDS = frozenset("""
PROGRAM END_PROGRAM FUNCTION_BLOCK END_FUNCTION_BLOCK FUNCTION END_FUNCTION
VAR VAR_INPUT VAR_OUTPUT VAR_IN_OUT VAR_GLOBAL VAR_EXTERNAL VAR_TEMP END_VAR
CONSTANT RETAIN NON_RETAIN AT
IF THEN ELSIF ELSE END_IF CASE OF END_CASE FOR TO BY DO END_FOR
WHILE END_WHILE REPEAT UNTIL END_REPEAT RETURN EXIT
AND OR XOR NOT MOD
CONFIGURATION END_CONFIGURATION RESOURCE ON END_RESOURCE TASK WITH
""".split())

INT_TYPE_NAMES = frozenset("SINT INT DINT LINT USINT UINT UDINT ULINT BYTE WORD DWORD LWORD".split())
REAL_TYPE_NAMES = frozenset({"REAL", "LREAL"})

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER = re.compile(r"(?:(2|8|16)#([0-9A-Fa-f_]+))|(\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?)")
_LOCATION = re.compile(r"%[IQM][XBWDL]?\d+(?:\.\d+)*", re.IGNORECASE)
_TIME_BODY = re.compile(r"-?[0-9][0-9A-Za-z_.]*")
_TIME_PART = re.compile(r"(\d+(?:\.\d+)?)(ms|d|h|m|s)")
_TIME_UNIT_MS = {"d": 86_400_000, "h": 3_600_000, "m": 60_000, "s": 1_000, "ms": 1}
_BOOL_BODY = re.compile(r"TRUE|FALSE|0|1", re.IGNORECASE)
_OPS2 = (":=", "=>", "<=", ">=", "<>", "**", "..")
_OPS1 = frozenset("+-*/()[],;:.=<>&")


@dataclass(slots=True)
class Token:
    kind: str        # ID, KW, INT, REAL, TIME, BOOL, LOC, OP, EOF
    value: object
    line: int
    col: int
    pos: int         # смещение начала лексемы в исходном тексте
    ty: str = ""     # явный тип литерала (INT#5 -> "INT", T#1s -> "TIME")


def parse_time_ms(body: str) -> int:
    """Тело литерала времени (без T#) -> миллисекунды. Пример: '1m30s' -> 90000."""
    s = body.replace("_", "").lower()
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    total = 0.0
    pos = 0
    for m in _TIME_PART.finditer(s):
        if m.start() != pos:
            raise ValueError(body)
        total += float(m.group(1)) * _TIME_UNIT_MS[m.group(2)]
        pos = m.end()
    if pos == 0 or pos != len(s):
        raise ValueError(body)
    ms = int(round(total))
    return -ms if neg else ms


def _number(m: re.Match) -> tuple[str, object]:
    if m.group(1):
        return "INT", int(m.group(2).replace("_", ""), int(m.group(1)))
    text = m.group(3).replace("_", "")
    if "." in text or "e" in text or "E" in text:
        return "REAL", float(text)
    return "INT", int(text)


def tokenize(src: str) -> list[Token]:
    """Разбивает текст ST на лексемы. Последняя лексема — EOF."""
    toks: list[Token] = []
    n = len(src)
    i = 0
    line = 1
    line_start = 0

    while i < n:
        c = src[i]
        if c == "\n":
            line += 1
            i += 1
            line_start = i
            continue
        if c in " \t\r\f﻿":
            i += 1
            continue
        col = i - line_start + 1
        if src.startswith("(*", i):
            j = src.find("*)", i + 2)
            if j < 0:
                raise STSyntaxError("незакрытый комментарий (* ... *)", line, col)
            chunk = src[i:j + 2]
            nl = chunk.count("\n")
            if nl:
                line += nl
                line_start = i + chunk.rfind("\n") + 1
            i = j + 2
            continue
        if src.startswith("//", i):
            j = src.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "%":
            m = _LOCATION.match(src, i)
            if not m:
                raise STSyntaxError("неверный прямой адрес", line, col)
            toks.append(Token("LOC", m.group(0).upper(), line, col, i))
            i = m.end()
            continue
        if c.isalpha() or c == "_":
            m = _IDENT.match(src, i)
            word = m.group(0)
            up = word.upper()
            j = m.end()
            if j < n and src[j] == "#":
                if up in ("T", "TIME"):
                    mb = _TIME_BODY.match(src, j + 1)
                    try:
                        if not mb:
                            raise ValueError(word)
                        ms = parse_time_ms(mb.group(0))
                    except ValueError:
                        raise STSyntaxError(f"неверный литерал времени {word}#...", line, col) from None
                    toks.append(Token("TIME", ms, line, col, i, "TIME"))
                    i = mb.end()
                    continue
                if up in INT_TYPE_NAMES or up in REAL_TYPE_NAMES:
                    k = j + 1
                    neg = k < n and src[k] == "-"
                    if neg:
                        k += 1
                    mn = _NUMBER.match(src, k)
                    if not mn:
                        raise STSyntaxError(f"неверный литерал {word}#...", line, col)
                    kind, val = _number(mn)
                    if up in REAL_TYPE_NAMES:
                        kind, val = "REAL", float(val)
                    elif kind == "REAL":
                        raise STSyntaxError(f"целый тип {word} с вещественным значением", line, col)
                    if neg:
                        val = -val
                    toks.append(Token(kind, val, line, col, i, up))
                    i = mn.end()
                    continue
                if up == "BOOL":
                    mb = _BOOL_BODY.match(src, j + 1)
                    if not mb:
                        raise STSyntaxError("неверный литерал BOOL#...", line, col)
                    toks.append(Token("BOOL", mb.group(0).upper() in ("TRUE", "1"), line, col, i, "BOOL"))
                    i = mb.end()
                    continue
                raise STSyntaxError(f"неизвестный типизированный литерал {word}#", line, col)
            if up in ("TRUE", "FALSE"):
                toks.append(Token("BOOL", up == "TRUE", line, col, i, "BOOL"))
            elif up in KEYWORDS:
                toks.append(Token("KW", up, line, col, i))
            else:
                toks.append(Token("ID", word, line, col, i))
            i = j
            continue
        if c.isdigit():
            m = _NUMBER.match(src, i)
            kind, val = _number(m)
            toks.append(Token(kind, val, line, col, i))
            i = m.end()
            continue
        two = src[i:i + 2]
        if two in _OPS2:
            toks.append(Token("OP", two, line, col, i))
            i += 2
            continue
        if c in _OPS1:
            toks.append(Token("OP", c, line, col, i))
            i += 1
            continue
        raise STSyntaxError(f"недопустимый символ {c!r}", line, col)
    toks.append(Token("EOF", None, line, i - line_start + 1, n))
    return toks

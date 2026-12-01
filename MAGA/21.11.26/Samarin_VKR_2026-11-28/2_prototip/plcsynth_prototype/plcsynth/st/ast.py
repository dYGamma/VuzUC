"""Узлы синтаксического дерева подмножества ST."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


# ---------------------------------------------------------------- выражения
@dataclass(kw_only=True)
class Expr:
    line: int = 0
    ty: str = ""          # тип, вычисленный при семантической проверке


@dataclass(kw_only=True)
class Lit(Expr):
    value: Any = None     # BOOL -> bool, целые -> int, REAL -> float, TIME -> int (мс)


@dataclass(kw_only=True)
class Name(Expr):
    id: str = ""


@dataclass(kw_only=True)
class Member(Expr):
    obj: Expr = None
    member: str = ""


@dataclass(kw_only=True)
class UnOp(Expr):
    op: str = ""          # "-" | "NOT"
    operand: Expr = None


@dataclass(kw_only=True)
class BinOp(Expr):
    op: str = ""
    left: Expr = None
    right: Expr = None


@dataclass(kw_only=True)
class Arg:
    name: Optional[str] = None
    value: Expr = None
    out: bool = False     # True для присваивания выхода "Port => var"
    line: int = 0


@dataclass(kw_only=True)
class Call(Expr):
    func: str = ""
    args: list = field(default_factory=list)


# ---------------------------------------------------------------- операторы
@dataclass(kw_only=True)
class Stmt:
    line: int = 0


@dataclass(kw_only=True)
class Assign(Stmt):
    target: Expr = None
    value: Expr = None


@dataclass(kw_only=True)
class CallStmt(Stmt):
    inst: str = ""
    args: list = field(default_factory=list)


@dataclass(kw_only=True)
class If(Stmt):
    branches: list = field(default_factory=list)     # [(условие, [операторы]), ...]
    else_body: Optional[list] = None


@dataclass(kw_only=True)
class Case(Stmt):
    selector: Expr = None
    cases: list = field(default_factory=list)        # [([(lo, hi), ...], [операторы]), ...]
    else_body: Optional[list] = None


@dataclass(kw_only=True)
class For(Stmt):
    var: str = ""
    start: Expr = None
    stop: Expr = None
    step: Optional[Expr] = None
    body: list = field(default_factory=list)


@dataclass(kw_only=True)
class While(Stmt):
    cond: Expr = None
    body: list = field(default_factory=list)


@dataclass(kw_only=True)
class Repeat(Stmt):
    body: list = field(default_factory=list)
    cond: Expr = None


@dataclass(kw_only=True)
class Return(Stmt):
    pass


@dataclass(kw_only=True)
class Exit(Stmt):
    pass


# ---------------------------------------------------------------- объявления
@dataclass(kw_only=True)
class VarDecl:
    name: str = ""
    type: str = ""
    init: Optional[Expr] = None
    location: Optional[str] = None
    section: str = "VAR"
    constant: bool = False
    line: int = 0


@dataclass(kw_only=True)
class POU:
    kind: str = ""                      # PROGRAM | FUNCTION_BLOCK
    name: str = ""
    decls: list = field(default_factory=list)
    body: list = field(default_factory=list)
    body_span: tuple = (0, 0)           # смещения тела в исходном тексте
    span: tuple = (0, 0)                # смещения всего POU
    line: int = 0


@dataclass(kw_only=True)
class Task:
    name: str = ""
    interval_ms: Optional[int] = None
    priority: int = 0


@dataclass(kw_only=True)
class ProgInst:
    name: str = ""
    task: Optional[str] = None
    pou: str = ""


@dataclass(kw_only=True)
class Configuration:
    name: str = ""
    tasks: list = field(default_factory=list)
    programs: list = field(default_factory=list)
    line: int = 0


@dataclass(kw_only=True)
class Unit:
    pous: list = field(default_factory=list)
    configs: list = field(default_factory=list)
    source: str = ""

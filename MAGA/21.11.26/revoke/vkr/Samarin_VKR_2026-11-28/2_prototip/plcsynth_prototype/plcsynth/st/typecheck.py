"""Семантическая проверка подмножества ST.

Проверяется то, на чём обычно спотыкается компилятор IEC 61131-3:
необъявленные идентификаторы, неизвестные типы, несовместимость типов
без явного преобразования (INT и REAL не смешиваются), вызовы ФБ с
несуществующими входами, условия не типа BOOL, соответствие типа
переменной размеру прямого адреса (%IX -> BOOL, %IW -> INT/UINT/WORD).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import ast as A

INT_TYPES = frozenset("SINT INT DINT LINT USINT UINT UDINT ULINT".split())
BIT_TYPES = frozenset("BYTE WORD DWORD LWORD".split())
REAL_TYPES = frozenset({"REAL", "LREAL"})
NUMERIC = INT_TYPES | REAL_TYPES
ELEMENTARY = INT_TYPES | BIT_TYPES | REAL_TYPES | {"BOOL", "TIME"}
ANY_INT_LIT = "ANY_INT_LIT"
ANY_REAL_LIT = "ANY_REAL_LIT"
INTLIKE = INT_TYPES | BIT_TYPES | {ANY_INT_LIT}
REALLIKE = REAL_TYPES | {ANY_REAL_LIT}

RANGES = {
    "SINT": (-128, 127), "INT": (-32768, 32767), "DINT": (-2**31, 2**31 - 1),
    "LINT": (-2**63, 2**63 - 1), "USINT": (0, 255), "UINT": (0, 65535),
    "UDINT": (0, 2**32 - 1), "ULINT": (0, 2**64 - 1), "BYTE": (0, 255),
    "WORD": (0, 65535), "DWORD": (0, 2**32 - 1), "LWORD": (0, 2**64 - 1),
}
BIT_WIDTH = {"BYTE": 8, "WORD": 16, "DWORD": 32, "LWORD": 64}

# Допустимые типы для размера прямого адреса
LOC_TYPES = {
    "X": {"BOOL"}, "B": {"BYTE", "SINT", "USINT"}, "W": {"WORD", "INT", "UINT"},
    "D": {"DWORD", "DINT", "UDINT", "REAL"}, "L": {"LWORD", "LINT", "ULINT", "LREAL"},
}


@dataclass
class FBSig:
    name: str
    inputs: dict
    outputs: dict
    locals: dict = field(default_factory=dict)
    std: bool = False


def _timer(name: str) -> FBSig:
    return FBSig(name, {"IN": "BOOL", "PT": "TIME"}, {"Q": "BOOL", "ET": "TIME"}, std=True)


STD_FBS = {
    "TON": _timer("TON"),
    "TOF": _timer("TOF"),
    "TP": _timer("TP"),
    "R_TRIG": FBSig("R_TRIG", {"CLK": "BOOL"}, {"Q": "BOOL"}, std=True),
    "F_TRIG": FBSig("F_TRIG", {"CLK": "BOOL"}, {"Q": "BOOL"}, std=True),
    "CTU": FBSig("CTU", {"CU": "BOOL", "R": "BOOL", "PV": "INT"}, {"Q": "BOOL", "CV": "INT"}, std=True),
}

# Функции преобразования типов X_TO_Y: имя -> (тип аргумента, тип результата)
CONVERSIONS: dict[str, tuple[str, str]] = {}
for _a in sorted(INT_TYPES | BIT_TYPES | REAL_TYPES | {"BOOL"}):
    for _b in sorted(INT_TYPES | BIT_TYPES | REAL_TYPES | {"BOOL"}):
        if _a != _b:
            CONVERSIONS[f"{_a}_TO_{_b}"] = (_a, _b)
for _t in ("DINT", "UDINT", "LINT", "INT"):
    CONVERSIONS[f"TIME_TO_{_t}"] = ("TIME", _t)
    CONVERSIONS[f"{_t}_TO_TIME"] = (_t, "TIME")

GENERIC_FUNCS = ("LIMIT", "MIN", "MAX", "ABS", "SEL", "TRUNC")


@dataclass
class Diag:
    level: str        # error | warning
    line: int
    message: str
    pou: str = ""

    def __str__(self) -> str:
        where = f"{self.pou}, строка {self.line}" if self.pou else f"строка {self.line}"
        return f"[{self.level}] {where}: {self.message}"


@dataclass
class Ent:
    decl: A.VarDecl
    ty: str


def unify(a: str, b: str) -> str | None:
    """Общий тип операндов бинарной операции или None, если нужно явное преобразование."""
    if a == b:
        return a
    if a == ANY_INT_LIT and (b in INT_TYPES or b in BIT_TYPES):
        return b
    if b == ANY_INT_LIT and (a in INT_TYPES or a in BIT_TYPES):
        return a
    if a == ANY_REAL_LIT and b in REAL_TYPES:
        return b
    if b == ANY_REAL_LIT and a in REAL_TYPES:
        return a
    return None


def compatible(target: str, src: str) -> bool:
    return src == target or unify(target, src) == target


def _lit_value(e: A.Expr):
    if isinstance(e, A.Lit):
        return e.value
    return None


class TypeChecker:
    def __init__(self, unit: A.Unit):
        self.unit = unit
        self.diags: list[Diag] = []
        self.fbs: dict[str, FBSig] = dict(STD_FBS)
        self.pous: dict[str, A.POU] = {}
        self.cur: A.POU | None = None
        self.scope: dict[str, Ent] = {}
        for p in unit.pous:
            key = p.name.upper()
            if key in self.pous or key in STD_FBS:
                self._err(p.line, f"повторное объявление {p.name}", p.name)
                continue
            self.pous[key] = p
            if p.kind == "FUNCTION_BLOCK":
                self.fbs[key] = FBSig(
                    p.name,
                    inputs={d.name.upper(): d.type.upper() for d in p.decls if d.section == "VAR_INPUT"},
                    outputs={d.name.upper(): d.type.upper() for d in p.decls if d.section == "VAR_OUTPUT"},
                    locals={d.name.upper(): d.type.upper() for d in p.decls
                            if d.section not in ("VAR_INPUT", "VAR_OUTPUT")},
                )

    def _reserved(self) -> frozenset:
        if not hasattr(self, "_reserved_cache"):
            from .lexer import KEYWORDS
            self._reserved_cache = frozenset(
                {k.upper() for k in KEYWORDS} | ELEMENTARY | set(self.fbs) | set(self.pous)
                | set(GENERIC_FUNCS) | set(CONVERSIONS))
        return self._reserved_cache

    # ------------------------------------------------------------ диагностика
    @staticmethod
    def _readable(msg: str) -> str:
        return msg.replace(ANY_INT_LIT, "целый литерал").replace(ANY_REAL_LIT, "вещественный литерал")

    def _err(self, line: int, msg: str, pou: str | None = None) -> None:
        where = pou if pou is not None else (self.cur.name if self.cur else "")
        self.diags.append(Diag("error", line, self._readable(msg), where))

    def _warn(self, line: int, msg: str) -> None:
        self.diags.append(Diag("warning", line, self._readable(msg), self.cur.name if self.cur else ""))

    # ------------------------------------------------------------ проход
    def check(self) -> list[Diag]:
        for p in self.unit.pous:
            self.check_pou(p)
        self.cur = None
        for c in self.unit.configs:
            for pi in c.programs:
                pou = self.pous.get(pi.pou.upper())
                if pou is None or pou.kind != "PROGRAM":
                    self._err(c.line, f"в конфигурации указана неизвестная программа {pi.pou}", c.name)
                if pi.task and pi.task.upper() not in {t.name.upper() for t in c.tasks}:
                    self._err(c.line, f"неизвестная задача {pi.task}", c.name)
        return self.diags

    def check_pou(self, p: A.POU) -> None:
        self.cur = p
        scope: dict[str, Ent] = {}
        for d in p.decls:
            key = d.name.upper()
            ty = d.type.upper()
            if key in scope:
                self._err(d.line, f"переменная {d.name} объявлена повторно")
                continue
            if key in self._reserved():
                # МЭК 61131-3 не различает регистр букв: tOn и TON — одно и то же имя
                self._err(d.line, f"имя переменной {d.name} совпадает с ключевым словом, типом, "
                                  f"стандартной функцией или блоком (регистр букв не различается)")
            if ty == p.name.upper():
                self._err(d.line, f"{p.name} не может содержать экземпляр самого себя")
                ty = "?"
            elif ty not in ELEMENTARY and ty not in self.fbs:
                self._err(d.line, f"неизвестный тип {d.type}")
                ty = "?"
            scope[key] = Ent(d, ty)
            if d.location:
                if p.kind != "PROGRAM" or d.section not in ("VAR", "VAR_GLOBAL"):
                    self._err(d.line, "прямые адреса допускаются только в VAR программы")
                size = d.location[2] if d.location[2] in "XBWDL" else "X"
                if d.location[2].isdigit():
                    size = "X" if ty == "BOOL" else "?"
                if ty != "?" and ty not in LOC_TYPES.get(size, set()):
                    self._err(d.line, f"тип {d.type} не соответствует адресу {d.location}")
            if d.init is not None:
                if ty in self.fbs:
                    self._err(d.line, "экземпляр ФБ не инициализируется значением")
                elif ty != "?":
                    self.scope = scope
                    t = self.expr(d.init)
                    if not isinstance(d.init, A.Lit):
                        self._err(d.line, "начальное значение должно быть литералом")
                    elif t != "?" and not compatible(ty, t):
                        self._err(d.line, f"начальное значение типа {t} несовместимо с {d.type}")
                    else:
                        self._range(ty, d.init, d.line)
        self.scope = scope
        self.stmts(p.body)

    def _range(self, ty: str, e: A.Expr, line: int) -> None:
        v = _lit_value(e)
        if ty in RANGES and isinstance(v, int) and not isinstance(v, bool):
            lo, hi = RANGES[ty]
            if not lo <= v <= hi:
                self._err(line, f"значение {v} вне диапазона типа {ty} [{lo}; {hi}]")

    # ------------------------------------------------------------ операторы
    def stmts(self, body: list) -> None:
        for s in body:
            self.stmt(s)

    def stmt(self, s: A.Stmt) -> None:
        if isinstance(s, A.Assign):
            t = self.lvalue(s.target)
            v = self.expr(s.value)
            if "?" not in (t, v):
                if not compatible(t, v):
                    self._err(s.line, f"нельзя присвоить значение типа {v} переменной типа {t}"
                              " без явного преобразования")
                else:
                    self._range(t, s.value, s.line)
        elif isinstance(s, A.CallStmt):
            self.call_stmt(s)
        elif isinstance(s, A.If):
            for cond, body in s.branches:
                t = self.expr(cond)
                if t not in ("BOOL", "?"):
                    self._err(s.line, f"условие IF должно иметь тип BOOL, а не {t}")
                self.stmts(body)
            if s.else_body:
                self.stmts(s.else_body)
        elif isinstance(s, A.Case):
            t = self.expr(s.selector)
            if t not in INTLIKE and t != "?":
                self._err(s.line, f"селектор CASE должен быть целым, а не {t}")
            for _labels, body in s.cases:
                self.stmts(body)
            if s.else_body:
                self.stmts(s.else_body)
        elif isinstance(s, A.For):
            ent = self.scope.get(s.var.upper())
            if ent is None:
                self._err(s.line, f"необъявленная переменная цикла {s.var}")
            elif ent.ty not in INT_TYPES:
                self._err(s.line, "переменная цикла FOR должна быть целой")
            for e in (s.start, s.stop, s.step):
                if e is not None and self.expr(e) not in INTLIKE | {"?"}:
                    self._err(s.line, "границы цикла FOR должны быть целыми")
            self.stmts(s.body)
        elif isinstance(s, (A.While, A.Repeat)):
            t = self.expr(s.cond)
            if t not in ("BOOL", "?"):
                self._err(s.line, f"условие цикла должно иметь тип BOOL, а не {t}")
            self.stmts(s.body)
        elif isinstance(s, (A.Return, A.Exit)):
            pass
        else:  # pragma: no cover
            self._err(getattr(s, "line", 0), f"неподдерживаемый оператор {type(s).__name__}")

    def lvalue(self, e: A.Expr) -> str:
        if isinstance(e, A.Name):
            ent = self.scope.get(e.id.upper())
            if ent is None:
                self._err(e.line, f"необъявленная переменная {e.id}")
                return "?"
            if ent.ty in self.fbs:
                self._err(e.line, f"нельзя присваивать значение экземпляру ФБ {e.id}")
                return "?"
            if ent.decl.constant:
                self._err(e.line, f"{e.id} — константа")
            if ent.decl.section == "VAR_INPUT" and self.cur and self.cur.kind == "FUNCTION_BLOCK":
                self._warn(e.line, f"запись во входную переменную {e.id}")
            if ent.decl.location and ent.decl.location.startswith("%I"):
                self._warn(e.line, f"запись в образ входов {ent.decl.location}")
            e.ty = ent.ty
            return ent.ty
        self._err(e.line, "присваивать можно только переменной; входы ФБ задаются при вызове")
        return "?"

    def call_stmt(self, s: A.CallStmt) -> None:
        ent = self.scope.get(s.inst.upper())
        if ent is None:
            self._err(s.line, f"необъявленный экземпляр {s.inst}")
            return
        sig = self.fbs.get(ent.ty)
        if sig is None:
            self._err(s.line, f"{s.inst} не является экземпляром функционального блока")
            return
        seen = set()
        for a in s.args:
            if a.name is None:
                self._err(a.line, f"при вызове {sig.name} параметры указываются по имени")
                continue
            k = a.name.upper()
            if k in seen:
                self._err(a.line, f"параметр {a.name} указан дважды")
            seen.add(k)
            if a.out:
                if k not in sig.outputs:
                    self._err(a.line, f"у {sig.name} нет выхода {a.name}")
                    continue
                t = self.lvalue(a.value)
                if t != "?" and not compatible(t, sig.outputs[k]):
                    self._err(a.line, f"выход {a.name} ({sig.outputs[k]}) нельзя присвоить переменной типа {t}")
            else:
                if k not in sig.inputs:
                    self._err(a.line, f"у {sig.name} нет входа {a.name}")
                    continue
                t = self.expr(a.value)
                if t != "?" and not compatible(sig.inputs[k], t):
                    self._err(a.line, f"вход {a.name} имеет тип {sig.inputs[k]}, передано {t}")
                else:
                    self._range(sig.inputs[k], a.value, a.line)

    # ------------------------------------------------------------ выражения
    def expr(self, e: A.Expr) -> str:
        t = self._expr(e)
        e.ty = t
        return t

    def _expr(self, e: A.Expr) -> str:
        if isinstance(e, A.Lit):
            return e.ty
        if isinstance(e, A.Name):
            ent = self.scope.get(e.id.upper())
            if ent is None:
                self._err(e.line, f"необъявленный идентификатор {e.id}")
                return "?"
            if ent.ty in self.fbs:
                self._err(e.line, f"экземпляр ФБ {e.id} нельзя использовать как значение")
                return "?"
            return ent.ty
        if isinstance(e, A.Member):
            if not isinstance(e.obj, A.Name):
                self._err(e.line, "вложенный доступ к членам не поддерживается")
                return "?"
            ent = self.scope.get(e.obj.id.upper())
            if ent is None:
                self._err(e.line, f"необъявленный экземпляр {e.obj.id}")
                return "?"
            sig = self.fbs.get(ent.ty)
            if sig is None:
                self._err(e.line, f"{e.obj.id} не является экземпляром ФБ")
                return "?"
            mk = e.member.upper()
            if mk in sig.outputs:
                return sig.outputs[mk]
            if mk in sig.inputs:
                return sig.inputs[mk]
            self._err(e.line, f"{e.member} не является входом или выходом {sig.name}")
            return "?"
        if isinstance(e, A.UnOp):
            t = self.expr(e.operand)
            if t == "?":
                return t
            if e.op == "NOT":
                if t != "BOOL" and t not in BIT_TYPES:
                    self._err(e.line, f"NOT применим к BOOL или битовым типам, а не к {t}")
                    return "?"
                return t
            if t not in NUMERIC and t not in (ANY_INT_LIT, ANY_REAL_LIT, "TIME"):
                self._err(e.line, f"унарный минус неприменим к {t}")
                return "?"
            return t
        if isinstance(e, A.BinOp):
            a = self.expr(e.left)
            b = self.expr(e.right)
            if "?" in (a, b):
                return "?"
            op = e.op
            if op in ("AND", "OR", "XOR"):
                if a == b == "BOOL":
                    return "BOOL"
                u = unify(a, b)
                if u in BIT_TYPES:
                    return u
                self._err(e.line, f"{op} требует операндов BOOL, получено {a} и {b}")
                return "?"
            if op in ("=", "<>", "<", ">", "<=", ">="):
                u = unify(a, b)
                if u is None:
                    self._err(e.line, f"сравнение несовместимых типов {a} и {b}")
                elif op not in ("=", "<>") and u == "BOOL":
                    self._err(e.line, f"операция {op} неприменима к BOOL")
                return "BOOL"
            if op in ("+", "-") and a == b == "TIME":
                return "TIME"
            if op in ("+", "-", "*", "/", "MOD", "**"):
                u = unify(a, b)
                if u is None or (u not in NUMERIC and u not in (ANY_INT_LIT, ANY_REAL_LIT)):
                    self._err(e.line, f"операция {op} над несовместимыми типами {a} и {b}"
                                      " — нужно явное преобразование")
                    return "?"
                if op == "MOD" and u not in INTLIKE:
                    self._err(e.line, "MOD применим только к целым")
                    return "?"
                if op == "**" and u not in REALLIKE:
                    self._err(e.line, "** применим только к вещественным")
                    return "?"
                return u
            self._err(e.line, f"неизвестная операция {op}")
            return "?"
        if isinstance(e, A.Call):
            return self.func_call(e)
        self._err(getattr(e, "line", 0), f"неподдерживаемое выражение {type(e).__name__}")
        return "?"

    def func_call(self, e: A.Call) -> str:
        fk = e.func.upper()
        if any(a.name is not None or a.out for a in e.args):
            self._err(e.line, f"аргументы функции {e.func} указываются позиционно")
        tys = [self.expr(a.value) for a in e.args]
        if "?" in tys:
            return "?"
        if fk in CONVERSIONS:
            src, dst = CONVERSIONS[fk]
            if len(tys) != 1:
                self._err(e.line, f"{e.func} принимает один аргумент")
                return "?"
            if not compatible(src, tys[0]):
                self._err(e.line, f"{e.func} ожидает {src}, передано {tys[0]}")
                return "?"
            return dst
        if fk == "TRUNC":
            if len(tys) != 1 or tys[0] not in REALLIKE:
                self._err(e.line, "TRUNC ожидает один вещественный аргумент")
                return "?"
            return "DINT"
        if fk == "ABS":
            if len(tys) != 1 or (tys[0] not in NUMERIC and tys[0] not in (ANY_INT_LIT, ANY_REAL_LIT)):
                self._err(e.line, "ABS ожидает один числовой аргумент")
                return "?"
            return tys[0]
        if fk in ("LIMIT", "MIN", "MAX", "SEL"):
            if fk == "LIMIT" and len(tys) != 3:
                self._err(e.line, "LIMIT(MN, IN, MX) принимает три аргумента")
                return "?"
            if fk == "SEL":
                if len(tys) != 3:
                    self._err(e.line, "SEL(G, IN0, IN1) принимает три аргумента")
                    return "?"
                if tys[0] != "BOOL":
                    self._err(e.line, "первый аргумент SEL должен быть BOOL")
                tys = tys[1:]
            if fk in ("MIN", "MAX") and len(tys) < 2:
                self._err(e.line, f"{fk} принимает не меньше двух аргументов")
                return "?"
            u = tys[0]
            for t in tys[1:]:
                u = unify(u, t)
                if u is None:
                    self._err(e.line, f"аргументы {fk} должны быть одного типа: {', '.join(tys)}")
                    return "?"
            return u
        if fk in self.fbs:
            self._err(e.line, f"{e.func} — функциональный блок, его нельзя вызывать в выражении")
            return "?"
        self._err(e.line, f"неизвестная функция {e.func}")
        return "?"


def check_unit(unit: A.Unit) -> tuple[list[Diag], TypeChecker]:
    tc = TypeChecker(unit)
    return tc.check(), tc

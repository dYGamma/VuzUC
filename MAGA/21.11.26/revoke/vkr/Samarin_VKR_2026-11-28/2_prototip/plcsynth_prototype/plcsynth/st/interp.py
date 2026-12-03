"""Исполнение программ на подмножестве ST для моделирования в замкнутом контуре.

Текст разбирается, проверяется (typecheck) и компилируется в замыкания Python.
Программа исполняется по циклам, как в ПЛК: модель объекта пишет входы,
выполняется один цикл программы, модель читает выходы. Время для таймеров
задаётся модельным, а не реальным (Runtime.now_ms).
"""
from __future__ import annotations

import math
from typing import Callable

from . import ast as A
from .parser import parse
from .typecheck import (ANY_INT_LIT, BIT_TYPES, BIT_WIDTH, CONVERSIONS, INT_TYPES, INTLIKE,
                        RANGES, REAL_TYPES, Diag, TypeChecker)

__all__ = ["STProgram", "STCompileError", "STRuntimeError", "compile_check"]


class STCompileError(Exception):
    def __init__(self, diags: list[Diag]):
        self.diags = diags
        super().__init__("\n".join(str(d) for d in diags))


class STRuntimeError(Exception):
    pass


class _Return(Exception):
    pass


class _Exit(Exception):
    pass


class Runtime:
    __slots__ = ("now_ms",)

    def __init__(self) -> None:
        self.now_ms = 0


def coercer(ty: str) -> Callable:
    """Функция приведения значения к типу переменной при присваивании (с переполнением по модулю)."""
    if ty == "BOOL":
        return bool
    if ty in RANGES:
        lo, hi = RANGES[ty]
        span = hi - lo + 1

        def co(v, lo=lo, span=span):
            return ((int(v) - lo) % span) + lo
        return co
    if ty in REAL_TYPES:
        return float
    if ty == "TIME":
        return int
    return lambda v: v


def default_value(ty: str):
    if ty == "BOOL":
        return False
    if ty in REAL_TYPES:
        return 0.0
    return 0


def _round_half_away(x: float) -> int:
    return int(math.floor(x + 0.5)) if x >= 0 else -int(math.floor(-x + 0.5))


def _idiv(a: int, b: int) -> int:
    if b == 0:
        raise STRuntimeError("целочисленное деление на ноль")
    q = abs(a) // abs(b)
    return q if (a >= 0) == (b >= 0) else -q


def _imod(a: int, b: int) -> int:
    if b == 0:
        raise STRuntimeError("MOD на ноль")
    return a - _idiv(a, b) * b


def _fdiv(a: float, b: float) -> float:
    if b == 0:
        raise STRuntimeError("деление на ноль")
    return a / b


# ------------------------------------------------------------------ стандартные ФБ
class _StdFB:
    __slots__ = ("vars", "rt", "_start", "_run", "_m")
    PORTS: dict = {}

    def __init__(self, rt: Runtime):
        self.vars = {k: default_value(t) for k, t in self.PORTS.items()}
        self.rt = rt
        self._start = 0
        self._run = False
        self._m = False


class TON(_StdFB):
    PORTS = {"IN": "BOOL", "PT": "TIME", "Q": "BOOL", "ET": "TIME"}

    def execute(self) -> None:
        v = self.vars
        if v["IN"]:
            if not self._run and not v["Q"]:
                self._start = self.rt.now_ms
                self._run = True
            if self._run:
                et = self.rt.now_ms - self._start
                if et >= v["PT"]:
                    v["ET"] = v["PT"]
                    v["Q"] = True
                    self._run = False
                else:
                    v["ET"] = et
        else:
            v["Q"] = False
            v["ET"] = 0
            self._run = False


class TOF(_StdFB):
    PORTS = {"IN": "BOOL", "PT": "TIME", "Q": "BOOL", "ET": "TIME"}

    def execute(self) -> None:
        v = self.vars
        if v["IN"]:
            v["Q"] = True
            v["ET"] = 0
            self._run = False
        else:
            if v["Q"] and not self._run:
                self._start = self.rt.now_ms
                self._run = True
            if self._run:
                et = self.rt.now_ms - self._start
                if et >= v["PT"]:
                    v["ET"] = v["PT"]
                    v["Q"] = False
                    self._run = False
                else:
                    v["ET"] = et


class TP(_StdFB):
    PORTS = {"IN": "BOOL", "PT": "TIME", "Q": "BOOL", "ET": "TIME"}

    def execute(self) -> None:
        v = self.vars
        if v["IN"] and not self._m and not self._run:
            self._start = self.rt.now_ms
            self._run = True
        self._m = v["IN"]
        if self._run:
            et = self.rt.now_ms - self._start
            if et >= v["PT"]:
                v["ET"] = v["PT"]
                v["Q"] = False
                self._run = False
            else:
                v["ET"] = et
                v["Q"] = True
        elif not v["IN"]:
            v["ET"] = 0


class R_TRIG(_StdFB):
    PORTS = {"CLK": "BOOL", "Q": "BOOL"}

    def execute(self) -> None:
        v = self.vars
        v["Q"] = v["CLK"] and not self._m
        self._m = v["CLK"]


class F_TRIG(_StdFB):
    PORTS = {"CLK": "BOOL", "Q": "BOOL"}

    def execute(self) -> None:
        v = self.vars
        v["Q"] = (not v["CLK"]) and self._m
        self._m = v["CLK"]


class CTU(_StdFB):
    PORTS = {"CU": "BOOL", "R": "BOOL", "PV": "INT", "Q": "BOOL", "CV": "INT"}

    def execute(self) -> None:
        v = self.vars
        if v["R"]:
            v["CV"] = 0
        elif v["CU"] and not self._m and v["CV"] < 32767:
            v["CV"] += 1
        self._m = v["CU"]
        v["Q"] = v["CV"] >= v["PV"]


STD_IMPL = {"TON": TON, "TOF": TOF, "TP": TP, "R_TRIG": R_TRIG, "F_TRIG": F_TRIG, "CTU": CTU}


# ------------------------------------------------------------------ пользовательские POU
class Instance:
    __slots__ = ("type", "vars")

    def __init__(self, type_: "POUType", vars_: dict):
        self.type = type_
        self.vars = vars_

    def execute(self) -> None:
        self.type.run(self)


class POUType:
    def __init__(self, pou: A.POU, prog: "STProgram"):
        self.pou = pou
        self.name = pou.name
        self.prog = prog
        self.decls = [(d.name.upper(), d.type.upper(), d) for d in pou.decls]
        self.types = {k: t for k, t, _ in self.decls}
        self.body: list[Callable] = []

    def new_instance(self) -> Instance:
        vars_: dict = {}
        for k, t, d in self.decls:
            if t in STD_IMPL or t in self.prog.types:
                vars_[k] = self.prog.new_fb(t)
            elif d.init is not None:
                vars_[k] = coercer(t)(d.init.value)
            else:
                vars_[k] = default_value(t)
        return Instance(self, vars_)

    def run(self, inst: Instance) -> None:
        env = inst.vars
        try:
            for s in self.body:
                s(env)
        except _Return:
            pass


# ------------------------------------------------------------------ программа
class STProgram:
    """Скомпилированная программа ST. Пример:

        prog = STProgram(text)
        prog.write_input("%IX0.0", True); prog.scan(); prog.read("%QX0.0")
    """

    MAX_LOOP = 100_000

    def __init__(self, source: str, program: str | None = None):
        self.source = source
        self.unit = parse(source)
        self.checker = TypeChecker(self.unit)
        self.diagnostics = self.checker.check()
        errors = [d for d in self.diagnostics if d.level == "error"]
        if errors:
            raise STCompileError(errors)
        self.rt = Runtime()
        self.types: dict[str, POUType] = {p.name.upper(): POUType(p, self) for p in self.unit.pous}
        for t in self.types.values():
            t.body = self._stmts(t.pou.body, t.types)
        # выбор программы и периода задачи
        self.cycle_ms = 20
        prog_name = program
        for c in self.unit.configs:
            for pi in c.programs:
                if prog_name is None:
                    prog_name = pi.pou
                for task in c.tasks:
                    if pi.task and task.name.upper() == pi.task.upper() and task.interval_ms:
                        self.cycle_ms = task.interval_ms
        if prog_name is None:
            progs = [p for p in self.unit.pous if p.kind == "PROGRAM"]
            if not progs:
                raise STCompileError([Diag("error", 0, "в тексте нет PROGRAM")])
            prog_name = progs[0].name
        self.main = self.types[prog_name.upper()]
        self.inst = self.main.new_instance()
        self.located = {d.location: (k, coercer(t)) for k, t, d in self.main.decls if d.location}

    # ------------------------------------------------------------ интерфейс
    def new_fb(self, tkey: str):
        if tkey in STD_IMPL:
            return STD_IMPL[tkey](self.rt)
        return self.types[tkey].new_instance()

    def scan(self) -> None:
        """Один цикл программы."""
        self.main.run(self.inst)

    def write_input(self, address: str, value) -> None:
        k, co = self.located[address.upper()]
        self.inst.vars[k] = co(value)

    def read(self, address: str):
        k, _ = self.located[address.upper()]
        return self.inst.vars[k]

    def _resolve(self, path: str):
        parts = path.upper().split(".")
        obj = self.inst
        types = self.main.types
        for p in parts[:-1]:
            obj = obj.vars[p]
            tname = types.get(p, "")
            types = self.types[tname].types if tname in self.types else getattr(obj, "PORTS", {})
        return obj, parts[-1], types.get(parts[-1], "")

    def get(self, path: str):
        obj, key, _ = self._resolve(path)
        return obj.vars[key]

    def set(self, path: str, value) -> None:
        obj, key, ty = self._resolve(path)
        obj.vars[key] = coercer(ty)(value) if ty else value

    # ------------------------------------------------------------ компиляция операторов
    def _stmts(self, body: list, types: dict) -> list[Callable]:
        return [self._stmt(s, types) for s in body]

    def _stmt(self, s: A.Stmt, types: dict) -> Callable:
        if isinstance(s, A.Assign):
            k = s.target.id.upper()
            co = coercer(types[k])
            f = self._expr(s.value)

            def run(env, k=k, co=co, f=f):
                env[k] = co(f(env))
            return run

        if isinstance(s, A.CallStmt):
            ik = s.inst.upper()
            sig = self.checker.fbs[types[ik]]
            ins, outs = [], []
            for a in s.args:
                pk = a.name.upper()
                if a.out:
                    tk = a.value.id.upper()
                    outs.append((pk, tk, coercer(types[tk])))
                else:
                    ins.append((pk, self._expr(a.value), coercer(sig.inputs[pk])))
            ins, outs = tuple(ins), tuple(outs)

            def run(env, ik=ik, ins=ins, outs=outs):
                inst = env[ik]
                iv = inst.vars
                for pk, f, co in ins:
                    iv[pk] = co(f(env))
                inst.execute()
                for pk, tk, co in outs:
                    env[tk] = co(iv[pk])
            return run

        if isinstance(s, A.If):
            branches = tuple((self._expr(c), tuple(self._stmts(b, types))) for c, b in s.branches)
            else_body = tuple(self._stmts(s.else_body, types)) if s.else_body else ()

            def run(env, branches=branches, else_body=else_body):
                for cond, body in branches:
                    if cond(env):
                        for b in body:
                            b(env)
                        return
                for b in else_body:
                    b(env)
            return run

        if isinstance(s, A.Case):
            sel = self._expr(s.selector)
            cases = tuple((tuple(labels), tuple(self._stmts(b, types))) for labels, b in s.cases)
            else_body = tuple(self._stmts(s.else_body, types)) if s.else_body else ()

            def run(env, sel=sel, cases=cases, else_body=else_body):
                v = sel(env)
                for labels, body in cases:
                    for lo, hi in labels:
                        if lo <= v <= hi:
                            for b in body:
                                b(env)
                            return
                for b in else_body:
                    b(env)
            return run

        if isinstance(s, A.For):
            k = s.var.upper()
            co = coercer(types[k])
            fs, fe = self._expr(s.start), self._expr(s.stop)
            fst = self._expr(s.step) if s.step is not None else (lambda env: 1)
            body = tuple(self._stmts(s.body, types))

            def run(env, k=k, co=co, fs=fs, fe=fe, fst=fst, body=body):
                step = fst(env)
                if step == 0:
                    raise STRuntimeError("шаг FOR равен нулю")
                env[k] = co(fs(env))
                stop = fe(env)
                try:
                    while (env[k] <= stop) if step > 0 else (env[k] >= stop):
                        for b in body:
                            b(env)
                        env[k] = co(env[k] + step)
                except _Exit:
                    pass
            return run

        if isinstance(s, A.While):
            cond = self._expr(s.cond)
            body = tuple(self._stmts(s.body, types))
            limit = self.MAX_LOOP

            def run(env, cond=cond, body=body):
                n = 0
                try:
                    while cond(env):
                        for b in body:
                            b(env)
                        n += 1
                        if n > limit:
                            raise STRuntimeError("превышено число итераций WHILE")
                except _Exit:
                    pass
            return run

        if isinstance(s, A.Repeat):
            cond = self._expr(s.cond)
            body = tuple(self._stmts(s.body, types))
            limit = self.MAX_LOOP

            def run(env, cond=cond, body=body):
                n = 0
                try:
                    while True:
                        for b in body:
                            b(env)
                        if cond(env):
                            break
                        n += 1
                        if n > limit:
                            raise STRuntimeError("превышено число итераций REPEAT")
                except _Exit:
                    pass
            return run

        if isinstance(s, A.Return):
            def run(env):
                raise _Return()
            return run

        if isinstance(s, A.Exit):
            def run(env):
                raise _Exit()
            return run

        raise STRuntimeError(f"неподдерживаемый оператор {type(s).__name__}")

    # ------------------------------------------------------------ компиляция выражений
    def _expr(self, e: A.Expr) -> Callable:
        if isinstance(e, A.Lit):
            v = e.value
            return lambda env, v=v: v
        if isinstance(e, A.Name):
            k = e.id.upper()
            return lambda env, k=k: env[k]
        if isinstance(e, A.Member):
            ok, mk = e.obj.id.upper(), e.member.upper()
            return lambda env, ok=ok, mk=mk: env[ok].vars[mk]
        if isinstance(e, A.UnOp):
            f = self._expr(e.operand)
            if e.op == "NOT":
                if e.ty == "BOOL":
                    return lambda env, f=f: not f(env)
                mask = (1 << BIT_WIDTH[e.ty]) - 1
                return lambda env, f=f, mask=mask: (~f(env)) & mask
            return lambda env, f=f: -f(env)
        if isinstance(e, A.BinOp):
            fa, fb = self._expr(e.left), self._expr(e.right)
            op = e.op
            isint = e.left.ty in INTLIKE and e.right.ty in INTLIKE
            if op == "+":
                return lambda env, fa=fa, fb=fb: fa(env) + fb(env)
            if op == "-":
                return lambda env, fa=fa, fb=fb: fa(env) - fb(env)
            if op == "*":
                return lambda env, fa=fa, fb=fb: fa(env) * fb(env)
            if op == "/":
                if isint:
                    return lambda env, fa=fa, fb=fb: _idiv(fa(env), fb(env))
                return lambda env, fa=fa, fb=fb: _fdiv(fa(env), fb(env))
            if op == "MOD":
                return lambda env, fa=fa, fb=fb: _imod(fa(env), fb(env))
            if op == "**":
                return lambda env, fa=fa, fb=fb: float(fa(env)) ** float(fb(env))
            if op == "=":
                return lambda env, fa=fa, fb=fb: fa(env) == fb(env)
            if op == "<>":
                return lambda env, fa=fa, fb=fb: fa(env) != fb(env)
            if op == "<":
                return lambda env, fa=fa, fb=fb: fa(env) < fb(env)
            if op == ">":
                return lambda env, fa=fa, fb=fb: fa(env) > fb(env)
            if op == "<=":
                return lambda env, fa=fa, fb=fb: fa(env) <= fb(env)
            if op == ">=":
                return lambda env, fa=fa, fb=fb: fa(env) >= fb(env)
            if e.ty == "BOOL":
                if op == "AND":
                    return lambda env, fa=fa, fb=fb: bool(fa(env)) and bool(fb(env))
                if op == "OR":
                    return lambda env, fa=fa, fb=fb: bool(fa(env)) or bool(fb(env))
                if op == "XOR":
                    return lambda env, fa=fa, fb=fb: bool(fa(env)) != bool(fb(env))
            else:
                if op == "AND":
                    return lambda env, fa=fa, fb=fb: fa(env) & fb(env)
                if op == "OR":
                    return lambda env, fa=fa, fb=fb: fa(env) | fb(env)
                if op == "XOR":
                    return lambda env, fa=fa, fb=fb: fa(env) ^ fb(env)
            raise STRuntimeError(f"неизвестная операция {op}")
        if isinstance(e, A.Call):
            return self._call(e)
        raise STRuntimeError(f"неподдерживаемое выражение {type(e).__name__}")

    def _call(self, e: A.Call) -> Callable:
        fk = e.func.upper()
        fs = tuple(self._expr(a.value) for a in e.args)
        if fk in CONVERSIONS:
            src, dst = CONVERSIONS[fk]
            co = coercer(dst)
            f = fs[0]
            if dst in INT_TYPES or dst in BIT_TYPES:
                if src in REAL_TYPES:
                    return lambda env, f=f, co=co: co(_round_half_away(f(env)))
                if src == "BOOL":
                    return lambda env, f=f, co=co: co(1 if f(env) else 0)
                return lambda env, f=f, co=co: co(f(env))
            if dst in REAL_TYPES:
                return lambda env, f=f: float(f(env))
            if dst == "BOOL":
                return lambda env, f=f: f(env) != 0
            return lambda env, f=f: int(f(env))          # -> TIME
        if fk == "TRUNC":
            f = fs[0]
            return lambda env, f=f: int(f(env))
        if fk == "ABS":
            f = fs[0]
            return lambda env, f=f: abs(f(env))
        if fk == "LIMIT":
            mn, x, mx = fs
            return lambda env, mn=mn, x=x, mx=mx: min(max(x(env), mn(env)), mx(env))
        if fk == "MIN":
            return lambda env, fs=fs: min(f(env) for f in fs)
        if fk == "MAX":
            return lambda env, fs=fs: max(f(env) for f in fs)
        if fk == "SEL":
            g, a, b = fs
            return lambda env, g=g, a=a, b=b: b(env) if g(env) else a(env)
        raise STRuntimeError(f"неизвестная функция {e.func}")


def compile_check(source: str) -> list[Diag]:
    """Разбор и семантическая проверка текста без исполнения. Возвращает список диагностик."""
    from .lexer import STSyntaxError
    try:
        unit = parse(source)
    except STSyntaxError as ex:
        return [Diag("error", ex.line, ex.message)]
    return TypeChecker(unit).check()

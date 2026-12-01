"""Синтаксический анализатор подмножества ST (рекурсивный спуск): текст -> st.ast.Unit."""
from __future__ import annotations

from . import ast as A
from .lexer import STSyntaxError, Token, tokenize

__all__ = ["parse", "Parser"]

VAR_SECTIONS = ("VAR", "VAR_INPUT", "VAR_OUTPUT", "VAR_IN_OUT", "VAR_GLOBAL", "VAR_EXTERNAL", "VAR_TEMP")
_LIT_KINDS = ("INT", "REAL", "TIME", "BOOL")


def parse(src: str) -> A.Unit:
    """Разбирает текст на POU (FUNCTION_BLOCK, PROGRAM) и конфигурации."""
    return Parser(src).parse_unit()


class Parser:
    def __init__(self, src: str):
        self.src = src
        self.toks = tokenize(src)
        self.i = 0

    # ------------------------------------------------------------ служебные
    @property
    def tok(self) -> Token:
        return self.toks[self.i]

    def peek(self, k: int = 1) -> Token:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def advance(self) -> Token:
        t = self.toks[self.i]
        if t.kind != "EOF":
            self.i += 1
        return t

    def is_kw(self, *names: str, t: Token | None = None) -> bool:
        t = t or self.tok
        return t.kind == "KW" and t.value in names

    def is_op(self, *ops: str, t: Token | None = None) -> bool:
        t = t or self.tok
        return t.kind == "OP" and t.value in ops

    def describe(self, t: Token | None = None) -> str:
        t = t or self.tok
        return "конец текста" if t.kind == "EOF" else repr(str(t.value))

    def fail(self, msg: str, t: Token | None = None):
        t = t or self.tok
        raise STSyntaxError(msg, t.line, t.col)

    def expect_kw(self, name: str) -> Token:
        if not self.is_kw(name):
            self.fail(f"ожидалось {name}, найдено {self.describe()}")
        return self.advance()

    def expect_op(self, op: str) -> Token:
        if not self.is_op(op):
            self.fail(f"ожидалось '{op}', найдено {self.describe()}")
        return self.advance()

    def expect_id(self) -> Token:
        if self.tok.kind != "ID":
            self.fail(f"ожидался идентификатор, найдено {self.describe()}")
        return self.advance()

    def skip_semicolon(self) -> None:
        if self.is_op(";"):
            self.advance()

    # ------------------------------------------------------------ верхний уровень
    def parse_unit(self) -> A.Unit:
        unit = A.Unit(source=self.src)
        while self.tok.kind != "EOF":
            if self.is_kw("FUNCTION_BLOCK"):
                unit.pous.append(self.parse_pou("FUNCTION_BLOCK", "END_FUNCTION_BLOCK"))
            elif self.is_kw("PROGRAM"):
                unit.pous.append(self.parse_pou("PROGRAM", "END_PROGRAM"))
            elif self.is_kw("CONFIGURATION"):
                unit.configs.append(self.parse_config())
            elif self.is_kw("FUNCTION"):
                self.fail("пользовательские FUNCTION в подмножестве не поддерживаются")
            else:
                self.fail(f"ожидалось FUNCTION_BLOCK, PROGRAM или CONFIGURATION, найдено {self.describe()}")
        return unit

    def parse_pou(self, kw: str, end_kw: str) -> A.POU:
        t = self.expect_kw(kw)
        name = self.expect_id().value
        decls: list[A.VarDecl] = []
        while self.is_kw(*VAR_SECTIONS):
            decls.extend(self.parse_var_section())
        start = self.tok.pos
        body = self.parse_stmts((end_kw,))
        end = self.tok.pos
        end_tok = self.expect_kw(end_kw)
        return A.POU(kind=kw, name=name, decls=decls, body=body, body_span=(start, end),
                     span=(t.pos, end_tok.pos + len(end_kw)), line=t.line)

    def parse_var_section(self) -> list[A.VarDecl]:
        section = self.advance().value
        constant = False
        while self.is_kw("CONSTANT", "RETAIN", "NON_RETAIN"):
            constant = constant or self.tok.value == "CONSTANT"
            self.advance()
        decls: list[A.VarDecl] = []
        while not self.is_kw("END_VAR"):
            if self.tok.kind == "EOF":
                self.fail("незакрытая секция переменных: нет END_VAR")
            names = [self.expect_id()]
            while self.is_op(","):
                self.advance()
                names.append(self.expect_id())
            location = None
            if self.is_kw("AT"):
                self.advance()
                t = self.advance()
                if t.kind != "LOC":
                    self.fail("после AT ожидался прямой адрес (%IX0.0, %QW1 ...)", t)
                location = t.value
                if len(names) > 1:
                    self.fail("прямой адрес можно указать только для одной переменной", t)
            self.expect_op(":")
            ty = self.tok
            if ty.kind != "ID":
                self.fail(f"ожидался тип переменной, найдено {self.describe()}")
            self.advance()
            init = None
            if self.is_op(":="):
                self.advance()
                init = self.parse_expr()
            self.expect_op(";")
            for n in names:
                decls.append(A.VarDecl(name=n.value, type=ty.value, init=init, location=location,
                                       section=section, constant=constant, line=n.line))
        self.expect_kw("END_VAR")
        return decls

    def parse_config(self) -> A.Configuration:
        t = self.expect_kw("CONFIGURATION")
        cfg = A.Configuration(name=self.expect_id().value, line=t.line)
        while not self.is_kw("END_CONFIGURATION"):
            if self.tok.kind == "EOF":
                self.fail("нет END_CONFIGURATION")
            if not self.is_kw("RESOURCE"):
                self.fail(f"ожидалось RESOURCE, найдено {self.describe()}")
            self.advance()
            self.expect_id()
            self.expect_kw("ON")
            self.expect_id()
            while not self.is_kw("END_RESOURCE"):
                if self.is_kw("TASK"):
                    self.advance()
                    task = A.Task(name=self.expect_id().value)
                    self.expect_op("(")
                    while not self.is_op(")"):
                        pname = self.expect_id().value.upper()
                        self.expect_op(":=")
                        val = self.parse_expr()
                        if pname == "INTERVAL" and isinstance(val, A.Lit):
                            task.interval_ms = int(val.value)
                        elif pname == "PRIORITY" and isinstance(val, A.Lit):
                            task.priority = int(val.value)
                        if self.is_op(","):
                            self.advance()
                    self.expect_op(")")
                    self.expect_op(";")
                    cfg.tasks.append(task)
                elif self.is_kw("PROGRAM"):
                    self.advance()
                    inst = A.ProgInst(name=self.expect_id().value)
                    if self.is_kw("WITH"):
                        self.advance()
                        inst.task = self.expect_id().value
                    self.expect_op(":")
                    inst.pou = self.expect_id().value
                    self.expect_op(";")
                    cfg.programs.append(inst)
                else:
                    self.fail(f"ожидалось TASK или PROGRAM, найдено {self.describe()}")
            self.expect_kw("END_RESOURCE")
            self.skip_semicolon()
        self.expect_kw("END_CONFIGURATION")
        return cfg

    # ------------------------------------------------------------ операторы
    def parse_stmts(self, stop_kws: tuple[str, ...]) -> list[A.Stmt]:
        body: list[A.Stmt] = []
        while not self.is_kw(*stop_kws):
            if self.tok.kind == "EOF":
                self.fail(f"неожиданный конец текста: ожидалось {' / '.join(stop_kws)}")
            s = self.parse_stmt()
            if s is not None:
                body.append(s)
        return body

    def parse_stmt(self) -> A.Stmt | None:
        t = self.tok
        if self.is_op(";"):
            self.advance()
            return None
        if t.kind == "KW":
            if t.value == "IF":
                return self.parse_if()
            if t.value == "CASE":
                return self.parse_case()
            if t.value == "FOR":
                return self.parse_for()
            if t.value == "WHILE":
                return self.parse_while()
            if t.value == "REPEAT":
                return self.parse_repeat()
            if t.value == "RETURN":
                self.advance()
                self.expect_op(";")
                return A.Return(line=t.line)
            if t.value == "EXIT":
                self.advance()
                self.expect_op(";")
                return A.Exit(line=t.line)
            self.fail(f"неожиданное ключевое слово {t.value}")
        if t.kind == "ID":
            if self.is_op("(", t=self.peek()):
                self.advance()
                args = self.parse_args()
                self.expect_op(";")
                return A.CallStmt(inst=t.value, args=args, line=t.line)
            target = self.parse_lvalue()
            self.expect_op(":=")
            value = self.parse_expr()
            self.expect_op(";")
            return A.Assign(target=target, value=value, line=t.line)
        self.fail(f"ожидался оператор, найдено {self.describe()}")
        return None

    def parse_lvalue(self) -> A.Expr:
        t = self.expect_id()
        node: A.Expr = A.Name(id=t.value, line=t.line)
        while self.is_op("."):
            self.advance()
            m = self.expect_id()
            node = A.Member(obj=node, member=m.value, line=m.line)
        return node

    def parse_args(self) -> list[A.Arg]:
        self.expect_op("(")
        args: list[A.Arg] = []
        if self.is_op(")"):
            self.advance()
            return args
        while True:
            t = self.tok
            if t.kind == "ID" and self.is_op(":=", t=self.peek()):
                self.advance()
                self.advance()
                args.append(A.Arg(name=t.value, value=self.parse_expr(), line=t.line))
            elif t.kind == "ID" and self.is_op("=>", t=self.peek()):
                self.advance()
                self.advance()
                args.append(A.Arg(name=t.value, value=self.parse_lvalue(), out=True, line=t.line))
            else:
                args.append(A.Arg(value=self.parse_expr(), line=t.line))
            if self.is_op(","):
                self.advance()
                continue
            self.expect_op(")")
            return args

    def parse_if(self) -> A.If:
        t = self.expect_kw("IF")
        node = A.If(line=t.line)
        cond = self.parse_expr()
        self.expect_kw("THEN")
        node.branches.append((cond, self.parse_stmts(("ELSIF", "ELSE", "END_IF"))))
        while self.is_kw("ELSIF"):
            self.advance()
            cond = self.parse_expr()
            self.expect_kw("THEN")
            node.branches.append((cond, self.parse_stmts(("ELSIF", "ELSE", "END_IF"))))
        if self.is_kw("ELSE"):
            self.advance()
            node.else_body = self.parse_stmts(("END_IF",))
        self.expect_kw("END_IF")
        self.skip_semicolon()
        return node

    def _at_case_label(self) -> bool:
        t = self.tok
        if t.kind == "INT":
            return True
        return self.is_op("-") and self.peek().kind == "INT"

    def _case_int(self) -> int:
        neg = False
        if self.is_op("-"):
            self.advance()
            neg = True
        t = self.tok
        if t.kind != "INT":
            self.fail(f"метка CASE должна быть целым числом, найдено {self.describe()}")
        self.advance()
        return -t.value if neg else t.value

    def parse_case(self) -> A.Case:
        t = self.expect_kw("CASE")
        node = A.Case(selector=self.parse_expr(), line=t.line)
        self.expect_kw("OF")
        while True:
            if self.is_kw("ELSE"):
                self.advance()
                node.else_body = self.parse_stmts(("END_CASE",))
                break
            if self.is_kw("END_CASE"):
                break
            if not self._at_case_label():
                self.fail(f"ожидалась метка CASE, найдено {self.describe()}")
            labels = []
            while True:
                lo = self._case_int()
                hi = lo
                if self.is_op(".."):
                    self.advance()
                    hi = self._case_int()
                labels.append((lo, hi))
                if self.is_op(","):
                    self.advance()
                    continue
                break
            self.expect_op(":")
            body: list[A.Stmt] = []
            while not (self._at_case_label() or self.is_kw("ELSE", "END_CASE")):
                if self.tok.kind == "EOF":
                    self.fail("нет END_CASE")
                s = self.parse_stmt()
                if s is not None:
                    body.append(s)
            node.cases.append((labels, body))
        self.expect_kw("END_CASE")
        self.skip_semicolon()
        return node

    def parse_for(self) -> A.For:
        t = self.expect_kw("FOR")
        var = self.expect_id().value
        self.expect_op(":=")
        start = self.parse_expr()
        self.expect_kw("TO")
        stop = self.parse_expr()
        step = None
        if self.is_kw("BY"):
            self.advance()
            step = self.parse_expr()
        self.expect_kw("DO")
        body = self.parse_stmts(("END_FOR",))
        self.expect_kw("END_FOR")
        self.skip_semicolon()
        return A.For(var=var, start=start, stop=stop, step=step, body=body, line=t.line)

    def parse_while(self) -> A.While:
        t = self.expect_kw("WHILE")
        cond = self.parse_expr()
        self.expect_kw("DO")
        body = self.parse_stmts(("END_WHILE",))
        self.expect_kw("END_WHILE")
        self.skip_semicolon()
        return A.While(cond=cond, body=body, line=t.line)

    def parse_repeat(self) -> A.Repeat:
        t = self.expect_kw("REPEAT")
        body = self.parse_stmts(("UNTIL",))
        self.expect_kw("UNTIL")
        cond = self.parse_expr()
        self.expect_kw("END_REPEAT")
        self.skip_semicolon()
        return A.Repeat(body=body, cond=cond, line=t.line)

    # ------------------------------------------------------------ выражения
    # Приоритеты IEC 61131-3 (от низшего): OR, XOR, AND/&, = <>, < > <= >=, + -, * / MOD, **, унарные
    def parse_expr(self) -> A.Expr:
        return self._binary(0)

    _LEVELS = (
        (("KW", "OR"),),
        (("KW", "XOR"),),
        (("KW", "AND"), ("OP", "&")),
        (("OP", "="), ("OP", "<>")),
        (("OP", "<"), ("OP", ">"), ("OP", "<="), ("OP", ">=")),
        (("OP", "+"), ("OP", "-")),
        (("OP", "*"), ("OP", "/"), ("KW", "MOD")),
        (("OP", "**"),),
    )

    def _binary(self, level: int) -> A.Expr:
        if level == len(self._LEVELS):
            return self._unary()
        left = self._binary(level + 1)
        ops = self._LEVELS[level]
        while (self.tok.kind, self.tok.value) in ops:
            t = self.advance()
            right = self._binary(level + 1)
            op = "AND" if t.value == "&" else t.value
            left = A.BinOp(op=op, left=left, right=right, line=t.line)
        return left

    def _unary(self) -> A.Expr:
        t = self.tok
        if self.is_op("-"):
            self.advance()
            operand = self._unary()
            if isinstance(operand, A.Lit) and operand.ty in ("", "ANY_INT_LIT", "ANY_REAL_LIT"):
                operand.value = -operand.value       # отрицательный литерал
                return operand
            return A.UnOp(op="-", operand=operand, line=t.line)
        if self.is_op("+"):
            self.advance()
            return self._unary()
        if self.is_kw("NOT"):
            self.advance()
            return A.UnOp(op="NOT", operand=self._unary(), line=t.line)
        return self._primary()

    def _primary(self) -> A.Expr:
        t = self.tok
        if t.kind in _LIT_KINDS:
            self.advance()
            if t.ty:
                ty = t.ty
            elif t.kind == "INT":
                ty = "ANY_INT_LIT"
            elif t.kind == "REAL":
                ty = "ANY_REAL_LIT"
            else:
                ty = t.kind
            return A.Lit(value=t.value, ty=ty, line=t.line)
        if self.is_op("("):
            self.advance()
            e = self.parse_expr()
            self.expect_op(")")
            return e
        if t.kind == "ID":
            self.advance()
            if self.is_op("("):
                return A.Call(func=t.value, args=self.parse_args(), line=t.line)
            node: A.Expr = A.Name(id=t.value, line=t.line)
            while self.is_op("."):
                self.advance()
                m = self.expect_id()
                node = A.Member(obj=node, member=m.value, line=m.line)
            return node
        self.fail(f"ожидалось выражение, найдено {self.describe()}")
        return None  # недостижимо

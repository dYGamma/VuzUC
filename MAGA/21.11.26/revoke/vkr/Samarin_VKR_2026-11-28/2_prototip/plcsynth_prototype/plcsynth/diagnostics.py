"""Диагностические сообщения синтеза.

Коды:
  S1..S9 — структура входного описания (ошибки уровня fatal останавливают синтез);
  N1..N3 — нормализация графа (свёртка клемм);
  R1..R5 — правила корректности схемы (раздел 3.2);
  M1     — нераспознанная группа устройств;
  G1     — ошибки проверки сгенерированного кода.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

LEVELS = ("fatal", "error", "warning", "info")


@dataclass
class Diagnostic:
    level: str
    code: str
    message: str
    elements: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def __str__(self) -> str:
        el = f" [{', '.join(map(str, self.elements))}]" if self.elements else ""
        return f"{self.level.upper():7s} {self.code}: {self.message}{el}"


def has_fatal(diags: list[Diagnostic]) -> bool:
    return any(d.level == "fatal" for d in diags)

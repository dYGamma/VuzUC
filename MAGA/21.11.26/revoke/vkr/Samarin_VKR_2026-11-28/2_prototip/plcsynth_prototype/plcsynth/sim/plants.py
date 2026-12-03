"""Модели объекта управления для проверки сгенерированной программы в замкнутом контуре.

MotorStarter — силовая часть пускателя: реле/контактор с задержками срабатывания и отпускания,
тепловое реле, двигатель как апериодическое звено первого порядка:
    tau * dn/dt = u - n,   n — относительная скорость (0..1), u = 1, если контактор замкнут и
    тепловое реле не сработало.
Tank — резервуар насосной станции:
    S * dh/dt = Q_in - sum(Q_i * n_i),
датчик уровня 4–20 мА: I = 4 + 16 * (h - h_lo) / (h_hi - h_lo), ограничение 3,8..20,5 мА
(насыщение по NAMUR NE 43), код АЦП: raw = raw_lo + (I - 4) / 16 * (raw_hi - raw_lo).
Обрыв линии моделируется током 0 мА.
"""
from __future__ import annotations


class MotorStarter:
    def __init__(self, name: str, coil: str, aux: str, ovl: str, *, aux_contact: str = "NO",
                 ovl_contact: str = "NC", t_close_ms: int = 60, t_open_ms: int = 40, tau_s: float = 0.8):
        self.name = name
        self.coil, self.aux, self.ovl = coil, aux, ovl
        self.aux_contact, self.ovl_contact = aux_contact, ovl_contact
        self.t_close_ms, self.t_open_ms, self.tau_s = t_close_ms, t_open_ms, tau_s
        self.closed = False          # главные контакты контактора
        self.tripped = False         # тепловое реле сработало
        self.speed = 0.0             # относительная скорость двигателя
        self.stuck_open = False      # неисправность: контактор не включается
        self.forced_open = False     # неисправность: контактор отпал (обрыв цепи катушки)
        self._pending = None
        self._since = 0

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        want = bool(prog.read(self.coil)) and not self.stuck_open and not self.forced_open
        if want != self.closed:
            if self._pending != want:
                self._pending, self._since = want, t_ms
            delay = self.t_close_ms if want else (0 if self.forced_open else self.t_open_ms)
            if t_ms - self._since >= delay:
                self.closed, self._pending = want, None
        else:
            self._pending = None
        u = 1.0 if (self.closed and not self.tripped) else 0.0
        self.speed += (u - self.speed) * (dt_ms / 1000.0) / self.tau_s
        aux = self.closed if self.aux_contact == "NO" else not self.closed
        ovl = self.tripped if self.ovl_contact == "NO" else not self.tripped
        prog.write_input(self.aux, aux)
        prog.write_input(self.ovl, ovl)


class Tank:
    def __init__(self, name: str, ai: str, pumps: list, *, area_m2: float, level_m: float, inflow_m3h: float,
                 range_lo_m: float, range_hi_m: float, h_max_m: float, raw_lo: int = 0, raw_hi: int = 27648,
                 switches: list | None = None):
        self.name, self.ai, self.pumps = name, ai, pumps        # pumps: [(MotorStarter, Q, м3/ч)]
        self.switches = switches or []                          # [(адрес DI, уровень срабатывания, NO|NC)]
        self.area, self.level, self.inflow = area_m2, level_m, inflow_m3h
        self.lo, self.hi, self.h_max = range_lo_m, range_hi_m, h_max_m
        self.raw_lo, self.raw_hi = raw_lo, raw_hi
        self.wire_break = False
        self.current_ma = 0.0

    def outflow_m3h(self) -> float:
        return sum(q * st.speed for st, q in self.pumps)

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        dh = (self.inflow - self.outflow_m3h()) / 3600.0 / self.area * (dt_ms / 1000.0)
        self.level = min(max(self.level + dh, 0.0), self.h_max)
        if self.wire_break:
            self.current_ma = 0.0
        else:
            i = 4.0 + 16.0 * (self.level - self.lo) / (self.hi - self.lo)
            self.current_ma = min(max(i, 3.8), 20.5)
        raw = round(self.raw_lo + (self.current_ma - 4.0) / 16.0 * (self.raw_hi - self.raw_lo))
        prog.write_input(self.ai, raw)
        for addr, level, contact in self.switches:        # поплавковые сигнализаторы уровня
            active = self.level >= level
            prog.write_input(addr, active if contact == "NO" else not active)


# ---------------------------------------------------------------- модели второго этапа (И3, схемы 3–9)
class Contactor:
    """Контактор с задержками срабатывания и отпускания; неисправности: не включается, сварились контакты."""

    def __init__(self, t_close_ms: int = 60, t_open_ms: int = 40):
        self.t_close_ms, self.t_open_ms = t_close_ms, t_open_ms
        self.closed = False
        self.stuck_open = False
        self.welded = False
        self._pending = None
        self._since = 0

    def step(self, want: bool, t_ms: int) -> bool:
        want = want and not self.stuck_open
        if self.welded and self.closed:
            return True
        if want != self.closed:
            if self._pending != want:
                self._pending, self._since = want, t_ms
            if t_ms - self._since >= (self.t_close_ms if want else self.t_open_ms):
                self.closed, self._pending = want, None
        else:
            self._pending = None
        return self.closed


def _contact(active: bool, contact: str) -> bool:
    """Состояние контакта датчика: NO замкнут при срабатывании, NC — в покое."""
    return active if contact == "NO" else not active


class ValveActuator:
    """Отсечной клапан: положение x (0 — закрыт, 1 — открыт), dx/dt = ±1/T_хода, пока соленоид
    под напряжением (открытие) или без напряжения (закрытие, пружинный возврат).
    Концевые выключатели срабатывают при x >= 0,98 («открыт») и x <= 0,02 («закрыт»)."""

    def __init__(self, name: str, sol: str, zo: str, zc: str, *, travel_s: float = 5.0,
                 zo_contact: str = "NO", zc_contact: str = "NC", x0: float = 0.0):
        self.name, self.sol, self.zo, self.zc = name, sol, zo, zc
        self.travel_s, self.zo_contact, self.zc_contact = travel_s, zo_contact, zc_contact
        self.x = x0
        self.stuck = False          # неисправность: клапан заклинило
        self.zo_stuck_on = False    # неисправность: концевик «открыт» залип в сработанном состоянии

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        target = 1.0 if prog.read(self.sol) else 0.0
        if not self.stuck:
            step = dt_ms / 1000.0 / self.travel_s
            self.x = min(target, self.x + step) if self.x < target else max(target, self.x - step)
        zo = self.x >= 0.98 or self.zo_stuck_on
        zc = self.x <= 0.02
        prog.write_input(self.zo, _contact(zo, self.zo_contact))
        prog.write_input(self.zc, _contact(zc, self.zc_contact))


class VFDDrive:
    """Частотный преобразователь с линейным разгоном и торможением (ramp_hz_s, Гц/с).
    Задание частоты по аналоговому входу ПЧ: f_ref = f_lo + (raw - raw_lo) / (raw_hi - raw_lo) * (f_hi - f_lo).
    Аварийный контакт NC замкнут, пока ПЧ исправен; обрыв цепи контакта даёт 0 на входе ПЛК."""

    def __init__(self, name: str, run: str, ref: str, fault: str, *, f_lo: float = 10.0, f_hi: float = 50.0,
                 raw_lo: int = 0, raw_hi: int = 27648, ramp_hz_s: float = 5.0, fault_contact: str = "NC"):
        self.name, self.run, self.ref, self.fault_addr = name, run, ref, fault
        self.f_lo, self.f_hi, self.raw_lo, self.raw_hi = f_lo, f_hi, raw_lo, raw_hi
        self.ramp, self.fault_contact = ramp_hz_s, fault_contact
        self.freq = 0.0
        self.f_ref = 0.0
        self.fault = False
        self.wire_break = False

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        running = bool(prog.read(self.run)) and not self.fault
        raw = prog.read(self.ref)
        self.f_ref = (self.f_lo + (raw - self.raw_lo) / (self.raw_hi - self.raw_lo) * (self.f_hi - self.f_lo)
                      if running else 0.0)
        step = self.ramp * dt_ms / 1000.0
        if self.freq < self.f_ref:
            self.freq = min(self.f_ref, self.freq + step)
        else:
            self.freq = max(self.f_ref, self.freq - step)
        sig = False if self.wire_break else _contact(self.fault, "NO" if self.fault_contact == "NO" else "NC")
        prog.write_input(self.fault_addr, sig)


class AnalogTransmitter:
    """Измерительный преобразователь 4–20 мА: I = 4 + 16 (v - lo) / (hi - lo), насыщение 3,8…20,5 мА.
    current_fn задаёт ток напрямую (сигнализация отказа по NAMUR NE 43), обрыв линии — 0 мА."""

    def __init__(self, name: str, ai: str, *, lo: float, hi: float, value_fn, raw_lo: int = 0, raw_hi: int = 27648):
        self.name, self.ai, self.lo, self.hi, self.value_fn = name, ai, lo, hi, value_fn
        self.raw_lo, self.raw_hi = raw_lo, raw_hi
        self.current_fn = None
        self.wire_break = False
        self.value = 0.0
        self.current_ma = 0.0

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        t = t_ms / 1000.0
        self.value = self.value_fn(t)
        if self.wire_break:
            i = 0.0
        elif self.current_fn is not None:
            i = self.current_fn(t)
        else:
            i = min(max(4.0 + 16.0 * (self.value - self.lo) / (self.hi - self.lo), 3.8), 20.5)
        self.current_ma = i
        prog.write_input(self.ai, round(self.raw_lo + (i - 4.0) / 16.0 * (self.raw_hi - self.raw_lo)))


class DiscreteSensor:
    """Дискретный датчик: active_fn(t) — сработал ли датчик; контакт NO или NC; дребезг — интервалы (с),
    в которых контакт ложно меняет состояние; обрыв цепи — 0 на входе ПЛК."""

    def __init__(self, name: str, di: str, active_fn, *, contact: str = "NO"):
        self.name, self.di, self.active_fn, self.contact = name, di, active_fn, contact
        self.bounce: list[tuple[float, float]] = []
        self.wire_break = False
        self.active = False

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        t = t_ms / 1000.0
        self.active = bool(self.active_fn(t))
        sig = _contact(self.active, self.contact)
        if any(a <= t < b for a, b in self.bounce):
            sig = not sig
        if self.wire_break:
            sig = False
        prog.write_input(self.di, sig)


class Belt:
    """Ленточный конвейер: скорость ленты v = v_max * n (n — относительная скорость двигателя);
    грузы длиной L движутся вместе с лентой; датчик в точке p сработал, если груз перекрывает p."""

    def __init__(self, name: str, motor, sensors: list, *, v_max: float = 0.5, items: list | None = None,
                 item_len: float = 0.1):
        self.name, self.motor, self.v_max, self.item_len = name, motor, v_max, item_len
        self.sensors = [DiscreteSensor(tag, addr, (lambda t, p=pos: self.covered(p)), contact=c)
                        for tag, addr, pos, c in sensors]
        self.items = list(items or [])

    def covered(self, pos: float) -> bool:
        return any(s <= pos < s + self.item_len for s in self.items)

    def sensor(self, tag: str) -> DiscreteSensor:
        return next(s for s in self.sensors if s.name == tag)

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        dx = self.v_max * self.motor.speed * dt_ms / 1000.0
        self.items = [s + dx for s in self.items]
        for s in self.sensors:
            s.update(t_ms, dt_ms, prog)


class ReversingStarter:
    """Реверсивный пускатель: контакторы «вперёд» и «назад», общее тепловое реле, двигатель
    tau dn/dt = u - n, u = +1 («вперёд»), -1 («назад»), 0. Фиксирует одновременное замыкание контакторов."""

    def __init__(self, name: str, coil_f: str, coil_r: str, aux_f: str, aux_r: str, ovl: str, *, tau_s: float = 0.5):
        self.name = name
        self.coil_f, self.coil_r, self.aux_f, self.aux_r, self.ovl = coil_f, coil_r, aux_f, aux_r, ovl
        self.kf, self.kr = Contactor(), Contactor()
        self.tau_s = tau_s
        self.tripped = False
        self.speed = 0.0
        self.both_closed_cycles = 0

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        f = self.kf.step(bool(prog.read(self.coil_f)), t_ms)
        r = self.kr.step(bool(prog.read(self.coil_r)), t_ms)
        if f and r:
            self.both_closed_cycles += 1
        u = 0.0 if self.tripped or (f and r) else (1.0 if f else (-1.0 if r else 0.0))
        self.speed += (u - self.speed) * (dt_ms / 1000.0) / self.tau_s
        prog.write_input(self.aux_f, f)
        prog.write_input(self.aux_r, r)
        prog.write_input(self.ovl, not self.tripped)          # тепловое реле, контакт NC


class StarDeltaStarter:
    """Пуск «звезда — треугольник»: линейный контактор, контакторы «звезда» и «треугольник»,
    тепловое реле. Двигатель: tau dn/dt = k u - n, k = 0,9 в «звезде», 1 в «треугольнике».
    Фиксирует одновременное замыкание «звезды» и «треугольника» (межфазное КЗ в реальной схеме)."""

    def __init__(self, name: str, coils: tuple, auxes: tuple, ovl: str, *, tau_s: float = 2.0):
        self.name = name
        self.coils, self.auxes, self.ovl = coils, auxes, ovl
        self.kl, self.ks, self.kd = Contactor(), Contactor(), Contactor()
        self.tau_s = tau_s
        self.tripped = False
        self.speed = 0.0
        self.star_delta_overlap_cycles = 0

    def update(self, t_ms: int, dt_ms: int, prog) -> None:
        line = self.kl.step(bool(prog.read(self.coils[0])), t_ms)
        star = self.ks.step(bool(prog.read(self.coils[1])), t_ms)
        delta = self.kd.step(bool(prog.read(self.coils[2])), t_ms)
        if star and delta:
            self.star_delta_overlap_cycles += 1
        k = 0.0 if (self.tripped or not line or (star and delta)) else (0.9 if star else (1.0 if delta else 0.0))
        self.speed += (k - self.speed) * (dt_ms / 1000.0) / self.tau_s
        for addr, val in zip(self.auxes, (line, star, delta)):
            prog.write_input(addr, val)
        prog.write_input(self.ovl, not self.tripped)

"""Опыт И3, второй этап: поведение сгенерированных программ в замкнутом контуре на объектах 3–9.

Объект 3 — отсечной клапан (схема 3), С10–С14; объект 4 — вентилятор с ПЧ (схема 4), С15–С18;
объект 5 — резервуар, только входы (схема 5), С19–С22; объект 6 — конвейер (схема 6), С23–С25;
объекты 7–9 — шаблоны расширения библиотеки (схемы 7, 8, 9 с patterns_ext), С26–С30.
Критерии заданы до прогона по спецификации ФБ (таблицы переходов, гл. 2) и записаны в SCENARIOS.
"""
from __future__ import annotations

import json

from common import RESULTS, SCHEMES_DIR, write_csv, write_json
from i3_closed_loop import at, first_time, rising_edges
from plcsynth.patterns_ext import EXTENDED_LIBRARY
from plcsynth.sim import (AnalogTransmitter, Belt, DiscreteSensor, MotorStarter, ReversingStarter, Simulation,
                          StarDeltaStarter, ValveActuator, VFDDrive)
from plcsynth.st import STProgram
from plcsynth.synth import synthesize

OUT = RESULTS / "i3"
OUT.mkdir(parents=True, exist_ok=True)
_PROGRAMS: dict[str, str] = {}


def program(scheme: str, ext: bool = False) -> STProgram:
    key = f"{scheme}{'_ext' if ext else ''}"
    if key not in _PROGRAMS:
        r = synthesize(SCHEMES_DIR / f"{scheme}.json", plcopen=False, library=EXTENDED_LIBRARY if ext else None)
        assert r.ok, [str(d) for d in r.diagnostics]
        (OUT / f"{key}.st").write_text(r.st_code, encoding="utf-8")
        _PROGRAMS[key] = r.st_code
    return STProgram(_PROGRAMS[key])


def edges_times(log, key, t_from=0.0, rising=True):
    out, prev = [], None
    for row in log:
        v = bool(row[key])
        if row["t"] >= t_from and prev is not None and v != prev and v == rising:
            out.append(row["t"])
        prev = v
    return out


# ------------------------------------------------------------------ объект 3: клапан, схема 3
TRAVEL_S, TRAVEL_TIME = 5.0, 8.0     # фактическое время хода модели; параметр TravelTime из схемы
CY3 = 0.02


def valve_sim():
    prog = program("03_valve")
    v = ValveActuator("XV1", sol="%QX0.0", zo="%IX0.0", zc="%IX0.1", travel_s=TRAVEL_S, zc_contact="NC")
    sim = Simulation(prog, [v])
    sim.probe("QOpen", lambda s: s.prog.read("%QX0.0"))
    for p in ("IsOpen", "IsClosed", "Alarm", "AlarmCode"):
        sim.probe_var(f"XV1.{p}", p)
    sim.probe("x", lambda s: v.x)
    return sim, v


def s10_valve_normal():
    sim, v = valve_sim()
    sim.set_var(0.5, "XV1_Open", True, "команда «Открыть»").set_var(8.0, "XV1_Open", False, "команда «Закрыть»")
    log = sim.run(14.0)
    tq = first_time(log, lambda r: r["QOpen"], 0.5)
    to = first_time(log, lambda r: r["IsOpen"], 0.5)
    tc = first_time(log, lambda r: r["IsClosed"], 8.0)
    ok = (tq is not None and tq - 0.5 <= CY3 + 1e-9 and to is not None and to - 0.5 <= TRAVEL_S
          and tc is not None and tc - 8.0 <= TRAVEL_S and not any(r["Alarm"] for r in log))
    return log, sim, ok, (f"соленоид через {(tq - 0.5) * 1000:.0f} мс; «Открыт» через {to - 0.5:.2f} с,"
                          f" «Закрыт» через {tc - 8.0:.2f} с после команды; аварий нет")


def s11_valve_stuck():
    sim, v = valve_sim()
    v.stuck = True
    sim.set_var(0.5, "XV1_Open", True, "«Открыть», клапан заклинило")
    log = sim.run(10.0)
    ta = first_time(log, lambda r: r["Alarm"], 0.5)
    dt = None if ta is None else ta - 0.5 - TRAVEL_TIME
    ok = (ta is not None and -1e-9 <= dt <= 3 * CY3 + 1e-9 and at(log, 9.5)["AlarmCode"] == 1
          and not at(log, ta + CY3)["QOpen"])
    return log, sim, ok, (f"авария с кодом {int(at(log, 9.5)['AlarmCode'])} через {ta - 0.5:.2f} с после команды"
                          f" (TravelTime = {TRAVEL_TIME:.0f} с), соленоид обесточен")


def s12_valve_switch_stuck():
    sim, v = valve_sim()
    sim.at(3.0, lambda s: setattr(v, "zo_stuck_on", True), "концевик «открыт» залип")
    sim.set_var(4.0, "XV1_Open", True, "команда «Открыть»")
    log = sim.run(6.0)
    ta = first_time(log, lambda r: r["Alarm"], 3.0)
    ok = (ta is not None and ta - 3.0 <= 2 * CY3 + 1e-9 and at(log, 5.0)["AlarmCode"] == 2
          and not any(r["QOpen"] for r in log if r["t"] >= 4.0))
    return log, sim, ok, (f"авария с кодом 2 через {(ta - 3.0) * 1000:.0f} мс после залипания;"
                          " команда «Открыть» не выполнена")


def s13_valve_reset():
    sim, v = valve_sim()
    v.stuck = True
    sim.set_var(0.5, "XV1_Open", True, "«Открыть», клапан заклинило")
    sim.at(10.0, lambda s: setattr(v, "stuck", False), "неисправность устранена")
    sim.pulse(11.0, "XV1_Reset", label="«Сброс»")
    log = sim.run(18.0)
    t_clear = first_time(log, lambda r: not r["Alarm"], 11.0)
    to = first_time(log, lambda r: r["IsOpen"], 11.0)
    ok = (at(log, 10.5)["Alarm"] and t_clear is not None and t_clear - 11.0 <= 2 * CY3 + 1e-9
          and to is not None and to - 11.0 <= TRAVEL_S + 2 * CY3 and not any(r["Alarm"] for r in log if r["t"] > t_clear))
    return log, sim, ok, (f"авария снята через {(t_clear - 11.0) * 1000:.0f} мс после сброса, команда «Открыть»"
                          f" выполнена повторно: «Открыт» через {to - 11.0:.2f} с; новых аварий нет")


def s14_valve_reverse():
    sim, v = valve_sim()
    sim.set_var(0.5, "XV1_Open", True, "команда «Открыть»")
    sim.set_var(5.0, "XV1_Open", False, "«Закрыть» во время хода (x = 0,9)")
    log = sim.run(14.0)
    tc = first_time(log, lambda r: r["IsClosed"], 5.0)
    ta = first_time(log, lambda r: r["Alarm"])
    back = 4.5   # обратный ход от x = 0,9
    ok = tc is not None and tc - 5.0 <= back + 2 * CY3 and ta is None
    alarm_txt = "аварий нет" if ta is None else f"ложная авария с кодом {int(at(log, ta)['AlarmCode'])} на {ta:.2f} с"
    return log, sim, ok, f"«Закрыт» через {tc - 5.0:.2f} с после команды «Закрыть»; {alarm_txt}"


# ------------------------------------------------------------------ объект 4: вентилятор с ПЧ, схема 4
CY4 = 0.02
RAW = 27648


def vfd_sim():
    prog = program("04_fan_vfd")
    d = VFDDrive("U1", run="%QX0.0", ref="%QW0", fault="%IX0.0", f_lo=10.0, f_hi=50.0, ramp_hz_s=5.0)
    sim = Simulation(prog, [d])
    sim.probe("QRun", lambda s: s.prog.read("%QX0.0"))
    sim.probe("SpeedRaw", lambda s: s.prog.read("%QW0"))
    sim.probe_var("M1.Alarm", "Alarm")
    sim.probe_var("M1.Running", "Running")
    sim.probe("freq", lambda s: d.freq)
    sim.probe("f_ref", lambda s: d.f_ref)
    return sim, d


def raw_for(f):
    return round((min(max(f, 10.0), 50.0) - 10.0) / 40.0 * RAW)


def s15_vfd_normal():
    sim, d = vfd_sim()
    sim.set_var(0.1, "M1_SpeedSp", 30.0, "задание 30 Гц")
    sim.pulse(0.5, "M1_Start", label="«Пуск»")
    sim.set_var(10.0, "M1_SpeedSp", 45.0, "задание 45 Гц")
    sim.pulse(20.0, "M1_Stop", label="«Стоп»")
    log = sim.run(30.0)
    tq = first_time(log, lambda r: r["QRun"], 0.5)
    t30 = first_time(log, lambda r: abs(r["freq"] - 30.0) < 0.1, 0.5)
    t45 = first_time(log, lambda r: abs(r["freq"] - 45.0) < 0.1, 10.0)
    toff = first_time(log, lambda r: not r["QRun"], 20.0)
    ok = (tq is not None and tq - 0.5 <= CY4 + 1e-9 and at(log, 9.0)["SpeedRaw"] == raw_for(30.0)
          and at(log, 19.0)["SpeedRaw"] == raw_for(45.0) and t30 is not None and t30 - 0.5 <= 6.0 + 2 * CY4
          and t45 is not None and t45 - 10.0 <= 3.0 + 2 * CY4 and toff is not None and toff - 20.0 <= CY4 + 1e-9
          and at(log, 21.0)["SpeedRaw"] == 0 and not any(r["Alarm"] for r in log))
    return log, sim, ok, (f"«Пуск» через {(tq - 0.5) * 1000:.0f} мс; код задания {int(at(log, 9.0)['SpeedRaw'])}"
                          f" (30 Гц) и {int(at(log, 19.0)['SpeedRaw'])} (45 Гц); 30 Гц через {t30 - 0.5:.2f} с,"
                          f" 45 Гц через {t45 - 10.0:.2f} с; «Стоп» через {(toff - 20.0) * 1000:.0f} мс; аварий нет")


def s16_vfd_limits():
    sim, d = vfd_sim()
    sim.pulse(0.5, "M1_Start", label="«Пуск»")
    plan = [(1.0, 70.0), (2.0, 0.0), (3.0, -5.0), (4.0, 50.0), (5.0, 10.0)]
    for t, f in plan:
        sim.set_var(t, "M1_SpeedSp", f, f"задание {f:g} Гц")
    log = sim.run(6.0)
    got = [int(at(log, t + 0.5)["SpeedRaw"]) for t, _ in plan]
    want = [raw_for(f) for _, f in plan]
    ok = got == want
    return log, sim, ok, ("коды задания " + ", ".join(f"{f:g} Гц → {g}".replace("-", "−") for (_, f), g in zip(plan, got))
                          + ("; все совпали с ожидаемыми" if ok else f"; ожидалось {want}"))


def s17_vfd_fault():
    sim, d = vfd_sim()
    sim.set_var(0.1, "M1_SpeedSp", 30.0, "")
    sim.pulse(0.5, "M1_Start", label="«Пуск»")
    sim.at(5.0, lambda s: setattr(d, "fault", True), "авария ПЧ")
    sim.at(7.0, lambda s: setattr(d, "fault", False), "авария ПЧ устранена")
    sim.pulse(7.5, "M1_Start", label="«Пуск» до сброса")
    sim.pulse(9.0, "M1_Reset", label="«Сброс»")
    sim.pulse(10.0, "M1_Start", label="«Пуск»")
    log = sim.run(13.0)
    ta = first_time(log, lambda r: r["Alarm"], 5.0)
    tq = first_time(log, lambda r: not r["QRun"], 5.0)
    latched = at(log, 8.5)["Alarm"] and not at(log, 8.5)["QRun"]
    t_clear = first_time(log, lambda r: not r["Alarm"], 9.0)
    t_run = first_time(log, lambda r: r["QRun"], 10.0)
    ok = (ta is not None and ta - 5.0 <= 2 * CY4 + 1e-9 and tq is not None and tq - 5.0 <= 2 * CY4 + 1e-9 and latched
          and t_clear is not None and t_clear - 9.0 <= 2 * CY4 + 1e-9 and t_run is not None and t_run - 10.0 <= 2 * CY4)
    return log, sim, ok, (f"авария через {(ta - 5.0) * 1000:.0f} мс, команда «Пуск» снята; авария удерживается"
                          f" до сброса и не даёт пуска; после сброса пуск через {(t_run - 10.0) * 1000:.0f} мс")


def s18_vfd_wire_break():
    sim, d = vfd_sim()
    sim.set_var(0.1, "M1_SpeedSp", 30.0, "")
    sim.pulse(0.5, "M1_Start", label="«Пуск»")
    sim.at(5.0, lambda s: setattr(d, "wire_break", True), "обрыв цепи аварийного контакта")
    log = sim.run(7.0)
    ta = first_time(log, lambda r: r["Alarm"], 5.0)
    ok = ta is not None and ta - 5.0 <= 2 * CY4 + 1e-9 and not at(log, ta + CY4)["QRun"]
    return log, sim, ok, f"обрыв воспринят как авария через {(ta - 5.0) * 1000:.0f} мс, ПЧ остановлен"


# ------------------------------------------------------------------ объект 5: резервуар, схема 5
CY5 = 0.05
LSB_LT, LSB_TT = 5.0 / RAW, 200.0 / RAW


def tank_sim(level_fn, temp_fn=lambda t: 20.0, lsh=4.5, lsl=0.5):
    prog = program("05_tank_level")
    lt = AnalogTransmitter("LT1", "%IW0", lo=0.0, hi=5.0, value_fn=level_fn)
    tt = AnalogTransmitter("TT1", "%IW1", lo=-50.0, hi=150.0, value_fn=temp_fn)
    sh = DiscreteSensor("LSH1", "%IX0.0", lambda t: level_fn(t) >= lsh, contact="NO")
    sl = DiscreteSensor("LSL1", "%IX0.1", lambda t: level_fn(t) <= lsl, contact="NC")
    sim = Simulation(prog, [lt, tt, sh, sl])
    for p in ("LT1.Value", "LT1.Status", "TT1.Value", "LSH1.Q", "LSL1.Q"):
        sim.probe_var(p, p.replace(".", "_"))
    sim.probe("level", lambda s: lt.value)
    sim.probe("temp", lambda s: tt.value)
    sim.probe("current_ma", lambda s: lt.current_ma)
    sim.probe("LSL1_raw", lambda s: s.prog.read("%IX0.1"))
    return sim, lt, tt, sh, sl


def s19_tank_scaling():
    sim, lt, tt, *_ = tank_sim(lambda t: min(max(t / 100.0 * 5.0, 0.0), 5.0),
                               lambda t: min(max(-50.0 + t / 100.0 * 200.0, -50.0), 150.0))
    log = sim.run(100.0)
    e_lt = max(abs(r["LT1_Value"] - r["level"]) for r in log)
    e_tt = max(abs(r["TT1_Value"] - r["temp"]) for r in log)
    ok = e_lt <= LSB_LT and e_tt <= LSB_TT and not any(r["LT1_Status"] for r in log)
    return log, sim, ok, (f"наибольшая ошибка LT1 {e_lt * 1000:.3f} мм (1 ед. АЦП = {LSB_LT * 1000:.3f} мм),"
                          f" TT1 {e_tt:.4f} °C (1 ед. АЦП = {LSB_TT:.4f} °C); статус «норма» на всём диапазоне")


def s20_tank_namur():
    sim, lt, *_ = tank_sim(lambda t: 2.0)
    lt.current_fn = lambda t: 3.0 + 0.1 * t           # 3,0 → 22,0 мА за 190 с
    log = sim.run(190.0)
    t_ok = first_time(log, lambda r: r["LT1_Status"] == 0)
    t_hi = first_time(log, lambda r: r["LT1_Status"] == 2, t_ok or 0.0)
    i_ok, i_hi = at(log, t_ok)["current_ma"], at(log, t_hi)["current_ma"]
    held = at(log, t_hi - CY5)["LT1_Value"]
    held_ok = all(abs(r["LT1_Value"] - held) < 1e-9 for r in log if r["t"] >= t_hi)
    first_status = log[0]["LT1_Status"]
    ok = first_status == 1 and abs(i_ok - 3.6) <= 0.01 and abs(i_hi - 21.0) <= 0.01 and held_ok
    return log, sim, ok, (f"статус 1 ниже {i_ok:.3f} мА, статус 2 выше {i_hi:.3f} мА (пороги NAMUR 3,6 и 21 мА);"
                          f" значение при отказе удерживается ({held:.3f} м)")


def _level_profile(t):
    if t < 60.0:
        return 1.0 - 0.8 * t / 60.0                     # 1,0 → 0,2 м, уровень 0,5 м пройден на 37,5 с
    return 0.2 + 4.8 * (t - 60.0) / 60.0                 # 0,2 → 5,0 м, уровень 4,5 м пройден на 113,75 с


def s21_tank_switches():
    sim, lt, tt, sh, sl = tank_sim(_level_profile)
    sl.bounce = [(10.0 + 5 * k, 10.2 + 5 * k) for k in range(5)]   # волнение: 200 мс при фильтре 500 мс
    log = sim.run(120.0)
    false_low = any(r["LSL1_Q"] for r in log if r["t"] < 37.5)
    t_low = first_time(log, lambda r: r["LSL1_Q"], 37.5)
    t_high = first_time(log, lambda r: r["LSH1_Q"], 113.75)
    ok = (not false_low and t_low is not None and 0.5 - 1e-9 <= t_low - 37.5 <= 0.5 + 2 * CY5 + 1e-9
          and t_high is not None and t_high - 113.75 <= 2 * CY5 + 1e-9)
    return log, sim, ok, (f"5 импульсов дребезга по 200 мс отфильтрованы; LSL1 через {(t_low - 37.5) * 1000:.0f} мс"
                          f" (фильтр 500 мс), LSH1 через {(t_high - 113.75) * 1000:.0f} мс после прохождения уровня")


def s22_tank_lsl_break():
    sim, lt, tt, sh, sl = tank_sim(lambda t: 2.0)
    sim.at(20.0, lambda s: setattr(sl, "wire_break", True), "обрыв цепи LSL1")
    log = sim.run(25.0)
    t_alarm = first_time(log, lambda r: r["LSL1_Q"], 20.0)
    ok = (not any(r["LSL1_Q"] for r in log if r["t"] < 20.0) and t_alarm is not None
          and 0.5 - 1e-9 <= t_alarm - 20.0 <= 0.5 + 2 * CY5 + 1e-9)
    return log, sim, ok, f"обрыв воспринят как низкий уровень через {(t_alarm - 20.0) * 1000:.0f} мс (контакт NC)"


# ------------------------------------------------------------------ объект 6: конвейер, схема 6
CY6 = 0.01
SENSORS6 = [("BG1", "%IX0.2", 1.0, "NO"), ("BG2", "%IX0.3", 2.0, "NO"), ("BG3", "%IX0.4", 3.0, "NO"),
            ("BG4", "%IX0.5", 4.0, "NC")]


def conveyor_sim(items, **starter_kw):
    prog = program("06_conveyor")
    m = MotorStarter("M1", coil="%QX0.0", aux="%IX0.0", ovl="%IX0.1", tau_s=0.8, **starter_kw)
    belt = Belt("B1", m, SENSORS6, v_max=0.5, items=items, item_len=0.1)
    sim = Simulation(prog, [m, belt])
    for tag in ("BG1", "BG2", "BG3", "BG4"):
        sim.probe_var(f"{tag}.Q", tag)
    for p in ("State", "AlarmCode", "Alarm"):
        sim.probe_var(f"M1.{p}", p)
    sim.probe("speed", lambda s: m.speed)
    return sim, m, belt


def s23_conveyor_count():
    items = [-0.5 - 0.6 * k for k in range(10)]
    sim, m, belt = conveyor_sim(items)
    sim.pulse(0.5, "M1_Start", label="«Пуск» конвейера")
    log = sim.run(32.0)
    counts = {tag: rising_edges(log, tag) for tag in ("BG1", "BG2", "BG3", "BG4")}
    ok = all(c == 10 for c in counts.values()) and at(log, 31.0)["State"] == 2 and not any(r["Alarm"] for r in log)
    return log, sim, ok, ("сосчитано грузов: " + ", ".join(f"{k} — {v}" for k, v in counts.items())
                          + " (BG4 с контактом NC); аварий нет")


def s24_conveyor_bounce():
    items = [-0.5 - 0.6 * k for k in range(5)]
    sim, m, belt = conveyor_sim(items)
    belt.sensor("BG1").bounce = [(0.5 + 0.5 * k, 0.51 + 0.5 * k) for k in range(8)]   # 8 импульсов по 10 мс
    sim.pulse(5.0, "M1_Start", label="«Пуск» после серии помех")
    log = sim.run(22.0)
    before = rising_edges([r for r in log if r["t"] < 5.0], "BG1")
    total = rising_edges(log, "BG1")
    ok = before == 0 and total == 5
    return log, sim, ok, f"помехи 8 × 10 мс при фильтре 20 мс: ложных срабатываний {before}; грузов сосчитано {total} из 5"


def s25_conveyor_fbtime():
    sim, m, belt = conveyor_sim([])
    m.stuck_open = True
    sim.pulse(0.5, "M1_Start", label="«Пуск», контактор не включается")
    log = sim.run(3.0)
    ta = first_time(log, lambda r: r["Alarm"], 0.5)
    dt = ta - 0.5 - 1.5
    ok = ta is not None and -1e-9 <= dt <= 3 * CY6 + 1e-9 and at(log, 2.5)["AlarmCode"] == 1
    return log, sim, ok, f"авария с кодом 1 через {ta - 0.5:.2f} с (FbTime = 1,5 с из атрибута KM1)"


# ------------------------------------------------------------------ объекты 7–9: шаблоны расширения
CY7 = 0.01


def rev_sim():
    prog = program("07_reversing_motor", ext=True)
    st = ReversingStarter("M1", coil_f="%QX0.0", coil_r="%QX0.1", aux_f="%IX0.0", aux_r="%IX0.1", ovl="%IX0.2")
    sim = Simulation(prog, [st])
    sim.probe("QFwd", lambda s: s.prog.read("%QX0.0"))
    sim.probe("QRev", lambda s: s.prog.read("%QX0.1"))
    sim.probe("Ff", lambda s: st.kf.closed)
    sim.probe("Fr", lambda s: st.kr.closed)
    for p in ("State", "AlarmCode", "Alarm", "Direction"):
        sim.probe_var(f"M1.{p}", p)
    sim.probe("speed", lambda s: st.speed)
    return sim, st


def s26_reversing():
    sim, st = rev_sim()
    sim.pulse(0.5, "M1_Fwd", label="«Вперёд»").pulse(3.0, "M1_Rev", label="«Назад» на ходу")
    sim.pulse(6.0, "M1_Stop", label="«Стоп»")
    log = sim.run(8.0)
    t2 = first_time(log, lambda r: r["State"] == 2, 0.5)
    tf_off = first_time(log, lambda r: not r["QFwd"], 3.0)
    t_rel = first_time(log, lambda r: not r["Ff"], 3.0)
    tr_on = first_time(log, lambda r: r["QRev"], 3.0)
    t4 = first_time(log, lambda r: r["State"] == 4, 3.0)
    t0 = first_time(log, lambda r: r["State"] == 0, 6.0)
    overlap = any(r["QFwd"] and r["QRev"] for r in log)
    ok = (t2 is not None and t2 - 0.5 <= 2.0 and tf_off - 3.0 <= CY7 + 1e-9 and tr_on - 3.0 >= 0.5 - 1e-9
          and tr_on > t_rel and t4 is not None and t0 is not None and t0 - 6.0 <= 2 * CY7 + 1e-9
          and not overlap and st.both_closed_cycles == 0 and not any(r["Alarm"] for r in log))
    return log, sim, ok, (f"«Вперёд» подтверждён через {(t2 - 0.5) * 1000:.0f} мс; при реверсе «вперёд» снят через"
                          f" {(tf_off - 3.0) * 1000:.0f} мс, «назад» подан через {(tr_on - 3.0) * 1000:.0f} мс"
                          f" (пауза 500 мс, контактор «вперёд» отпал через {(t_rel - 3.0) * 1000:.0f} мс);"
                          " одновременных команд и замыканий нет")


def s27_reversing_weld():
    sim, st = rev_sim()
    sim.pulse(0.5, "M1_Fwd", label="«Вперёд»")
    sim.at(2.0, lambda s: setattr(st.kf, "welded", True), "сварились контакты «вперёд»")
    sim.pulse(3.0, "M1_Rev", label="«Назад»")
    log = sim.run(7.0)
    ta = first_time(log, lambda r: r["Alarm"], 3.0)
    dt = None if ta is None else ta - 3.0 - 2.0
    ok = (not any(r["QRev"] for r in log) and ta is not None and -1e-9 <= dt <= 3 * CY7 + 1e-9
          and at(log, 6.5)["AlarmCode"] == 4 and st.both_closed_cycles == 0)
    return log, sim, ok, (f"команда «назад» не подана (блокировка); авария с кодом {int(at(log, 6.5)['AlarmCode'])}"
                          f" через {ta - 3.0:.2f} с после запроса реверса (FbTime = 2 с)")


def sd_sim():
    prog = program("08_star_delta", ext=True)
    st = StarDeltaStarter("M1", ("%QX0.0", "%QX0.1", "%QX0.2"), ("%IX0.0", "%IX0.1", "%IX0.2"), "%IX0.3")
    sim = Simulation(prog, [st])
    for name, a in (("QLine", "%QX0.0"), ("QStar", "%QX0.1"), ("QDelta", "%QX0.2")):
        sim.probe(name, lambda s, a=a: s.prog.read(a))
    sim.probe("Fs", lambda s: st.ks.closed)
    sim.probe("Fd", lambda s: st.kd.closed)
    for p in ("State", "AlarmCode", "Alarm", "Running"):
        sim.probe_var(f"M1.{p}", p)
    sim.probe("speed", lambda s: st.speed)
    return sim, st


def s28_star_delta():
    sim, st = sd_sim()
    sim.pulse(0.5, "M1_Start", label="«Пуск»")
    log = sim.run(9.0)
    ts_off = first_time(log, lambda r: not r["QStar"], 0.6)
    t_rel = first_time(log, lambda r: not r["Fs"], ts_off or 0.6)
    td_on = first_time(log, lambda r: r["QDelta"], 0.5)
    t_run = first_time(log, lambda r: r["Running"], 0.5)
    star_ok = at(log, 1.0)["QLine"] and at(log, 1.0)["QStar"]
    ok = (star_ok and ts_off is not None and abs(ts_off - 0.5 - 5.0) <= 3 * CY7 + 1e-9 and td_on is not None
          and td_on - t_rel >= 0.05 - 1e-9 and t_run is not None and not any(r["QStar"] and r["QDelta"] for r in log)
          and st.star_delta_overlap_cycles == 0 and not any(r["Alarm"] for r in log))
    return log, sim, ok, (f"«звезда» {ts_off - 0.5:.2f} с, «треугольник» подан через"
                          f" {(td_on - t_rel) * 1000:.0f} мс после отпадания «звезды»; «Работа» на {t_run:.2f} с;"
                          " одновременного включения нет")


def s29_star_weld():
    sim, st = sd_sim()
    sim.pulse(0.5, "M1_Start", label="«Пуск»")
    sim.at(2.0, lambda s: setattr(st.ks, "welded", True), "сварились контакты «звезда»")
    log = sim.run(8.0)
    ts_off = first_time(log, lambda r: not r["QStar"], 0.6)
    ta = first_time(log, lambda r: r["Alarm"], 0.5)
    dt = None if ta is None or ts_off is None else ta - ts_off - 1.0
    ok = (not any(r["QDelta"] for r in log) and ta is not None and -1e-9 <= dt <= 3 * CY7 + 1e-9
          and at(log, 7.5)["AlarmCode"] == 4 and st.star_delta_overlap_cycles == 0)
    return log, sim, ok, (f"«треугольник» не подан; авария с кодом {int(at(log, 7.5)['AlarmCode'])} через"
                          f" {ta - ts_off:.2f} с после снятия команды «звезда» (FbTime = 1 с)")


def s30_lamp():
    prog = program("09_sewage_pump_station", ext=True)
    sim = Simulation(prog, [])
    sim.probe("HL1", lambda s: s.prog.read("%QX0.4"))
    sim.probe("HL2", lambda s: s.prog.read("%QX0.5"))
    sim.set_var(1.0, "HL1_On", True, "HL1 «горит»")
    sim.set_var(1.0, "HL2_On", True, "").set_var(1.0, "HL2_Flash", True, "HL2 «мигает»")
    sim.set_var(7.0, "HL1_On", False, "HL1 погашена").set_var(7.0, "HL2_On", False, "")
    log = sim.run(8.0)
    cy = prog.cycle_ms / 1000.0
    t1 = first_time(log, lambda r: r["HL1"], 1.0)
    tog = [t for t in edges_times(log, "HL2", 1.0, True) + edges_times(log, "HL2", 1.0, False) if t < 7.0]
    tog.sort()
    halves = [b - a for a, b in zip(tog, tog[1:])]
    off1 = first_time(log, lambda r: not r["HL1"] and not r["HL2"], 7.0)
    ok = (t1 is not None and t1 - 1.0 <= cy + 1e-9 and len(halves) >= 8
          and all(0.5 - 1e-9 <= h <= 0.5 + 2 * cy + 1e-9 for h in halves) and off1 is not None and off1 - 7.0 <= cy + 1e-9)
    return log, sim, ok, (f"HL1 включена через {(t1 - 1.0) * 1000:.0f} мс; HL2: {len(halves)} полупериодов"
                          f" {min(halves) * 1000:.0f}…{max(halves) * 1000:.0f} мс (HalfPeriod = 500 мс, цикл"
                          f" {cy * 1000:.0f} мс); гашение через {(off1 - 7.0) * 1000:.0f} мс")


SCENARIOS = [
    ("С10", "клапан", "открытие и закрытие", "соленоид ≤ 1 цикла; «Открыт»/«Закрыт» ≤ времени хода 5 с; без аварий",
     s10_valve_normal),
    ("С11", "клапан", "клапан не открывается", "авария, код 1, через TravelTime 8 с (+ ≤ 3 цикла); соленоид обесточен",
     s11_valve_stuck),
    ("С12", "клапан", "залипание концевика «открыт»", "авария, код 2, ≤ 2 циклов; команда «Открыть» не выполняется",
     s12_valve_switch_stuck),
    ("С13", "клапан", "сброс аварии", "авария снята ≤ 2 циклов после сброса; команда выполняется повторно; новых"
     " аварий нет", s13_valve_reset),
    ("С14", "клапан", "смена команды во время хода", "клапан закрыт ≤ 4,5 с (+ 2 цикла) после команды «Закрыть»;"
     " без аварий (время хода отсчитывается от последней команды)", s14_valve_reverse),
    ("С15", "вентилятор с ПЧ", "пуск, смена задания, останов", "команды ≤ 1 цикла; коды задания 13 824 и 24 192;"
     " разгон по рампе 5 Гц/с; после «Стоп» код 0; без аварий", s15_vfd_normal),
    ("С16", "вентилятор с ПЧ", "ограничение задания", "задание ограничено диапазоном 10…50 Гц: коды 0…27 648",
     s16_vfd_limits),
    ("С17", "вентилятор с ПЧ", "авария ПЧ", "авария ≤ 2 циклов, команда снята; авария удерживается до сброса;"
     " после сброса пуск ≤ 2 циклов", s17_vfd_fault),
    ("С18", "вентилятор с ПЧ", "обрыв цепи аварийного контакта", "обрыв воспринимается как авария ≤ 2 циклов"
     " (контакт NC)", s18_vfd_wire_break),
    ("С19", "резервуар", "масштабирование LT1 и TT1", "ошибка ≤ 1 единицы АЦП по всему диапазону; статус «норма»",
     s19_tank_scaling),
    ("С20", "резервуар", "сигнализация отказа датчика", "пороги статусов 3,6 и 21 мА ± 0,01 мА; значение"
     " удерживается", s20_tank_namur),
    ("С21", "резервуар", "сигнализаторы уровня и дребезг", "дребезг 200 мс не проходит фильтр 500 мс; LSL1 через"
     " 500 мс (+ ≤ 2 цикла); LSH1 ≤ 2 циклов", s21_tank_switches),
    ("С22", "резервуар", "обрыв цепи LSL1", "обрыв воспринимается как низкий уровень через 500 мс (+ ≤ 2 цикла)",
     s22_tank_lsl_break),
    ("С23", "конвейер", "счёт грузов датчиками BG1–BG4", "каждый датчик насчитывает 10 грузов из 10; без аварий",
     s23_conveyor_count),
    ("С24", "конвейер", "помехи на входе BG1", "помехи 10 мс не проходят фильтр 20 мс; грузы сосчитаны точно",
     s24_conveyor_bounce),
    ("С25", "конвейер", "нет подтверждения пуска", "авария, код 1, через FbTime 1,5 с из схемы (+ ≤ 3 цикла)",
     s25_conveyor_fbtime),
    ("С26", "реверсивный двигатель*", "реверс на ходу", "«вперёд» снят ≤ 1 цикла; «назад» не раньше паузы 500 мс и"
     " после отпадания «вперёд»; одновременных команд и замыканий нет", s26_reversing),
    ("С27", "реверсивный двигатель*", "сварились контакты «вперёд»", "«назад» не подаётся; авария, код 4, через"
     " FbTime (+ ≤ 3 цикла)", s27_reversing_weld),
    ("С28", "«звезда — треугольник»*", "штатный пуск", "«звезда» 5 с (± 3 цикла); «треугольник» ≥ 50 мс после"
     " отпадания «звезды»; одновременного включения нет", s28_star_delta),
    ("С29", "«звезда — треугольник»*", "не отпал контактор «звезда»", "«треугольник» не подаётся; авария, код 4,"
     " через FbTime (+ ≤ 3 цикла)", s29_star_weld),
    ("С30", "сигнальные лампы*", "постоянный свет и мигание", "включение ≤ 1 цикла; полупериод 500 мс (+ ≤ 2 цикла)",
     s30_lamp),
]


def run() -> dict:
    rows, logs = [], {}
    for sid, obj, title, criterion, fn in SCENARIOS:
        log, sim, ok, measured = fn()
        logs[sid] = (log, sim.marks)
        write_csv(OUT / f"{sid}_log.csv", log)
        rows.append({"id": sid, "object": obj, "scenario": title, "criterion": criterion,
                     "measured": measured, "passed": bool(ok), "cycles": len(log)})
        print(f"{sid} {'ПРОЙДЕН ' if ok else 'НЕ ПРОЙДЕН'} {title}: {measured}")
    write_csv(RESULTS / "i3_objects.csv", rows)
    summary = {"scenarios": len(rows), "passed": sum(r["passed"] for r in rows),
               "total_cycles": sum(r["cycles"] for r in rows),
               "failed": [r["id"] for r in rows if not r["passed"]]}
    write_json(RESULTS / "i3_objects_summary.json", summary)
    from i3_plots2 import plot_all
    plot_all(logs, valve_v1_log())
    return summary


def valve_v1_log():
    """С14 с первой версией FB_Valve (results/defects/FB_Valve_v1.st) — для диаграммы «до/после»."""
    import re
    v1 = (RESULTS / "defects" / "FB_Valve_v1.st").read_text(encoding="utf-8").strip()
    program("03_valve")
    code = re.sub(r"FUNCTION_BLOCK FB_Valve.*?END_FUNCTION_BLOCK", lambda m: v1, _PROGRAMS["03_valve"], flags=re.S)
    prog = STProgram(code)
    v = ValveActuator("XV1", sol="%QX0.0", zo="%IX0.0", zc="%IX0.1", travel_s=TRAVEL_S, zc_contact="NC")
    sim = Simulation(prog, [v])
    sim.probe_var("XV1.Alarm", "Alarm")
    sim.probe_var("XV1.AlarmCode", "AlarmCode")
    sim.set_var(0.5, "XV1_Open", True, "команда «Открыть»")
    sim.set_var(5.0, "XV1_Open", False, "«Закрыть» во время хода (x = 0,9)")
    return sim.run(14.0)


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))

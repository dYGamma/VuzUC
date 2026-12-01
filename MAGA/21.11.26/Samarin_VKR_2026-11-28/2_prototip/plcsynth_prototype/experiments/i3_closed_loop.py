"""Опыт И3: поведение сгенерированной программы в замкнутом контуре с моделью объекта.

Программа синтезируется из схемы, исполняется интерпретатором ST по циклам ПЛК, входы и выходы
связаны с моделями объекта (plcsynth.sim.plants). Для каждого сценария заранее задан критерий
по таблице переходов FB_MotorDirect и по логике насосной станции; результат — «пройден» или нет
с измеренными значениями.

Объект 1 — двигатель прямого пуска (схема 1, цикл 10 мс), сценарии С1–С6.
Объект 2 — дренажная насосная станция (схема 2, цикл 100 мс, логика верхнего уровня
experiments/user_logic/pump_station.st), сценарии С7–С9.
"""
from __future__ import annotations

import json

from common import RESULTS, SCHEMES_DIR, USER_LOGIC, write_csv, write_json
from plcsynth.sim import MotorStarter, Simulation, Tank
from plcsynth.st import STProgram
from plcsynth.synth import synthesize

OUT = RESULTS / "i3"
OUT.mkdir(parents=True, exist_ok=True)

FB_TIME_MOTOR = 2.0     # с, из схемы 1 (KM1.feedback_timeout_ms)
FB_TIME_PUMP = 3.0      # с, из схемы 2
LEVEL_HIGH, LEVEL_LOW = 1.6, 0.4
LSH_LEVEL = 1.8         # м, уровень срабатывания поплавкового сигнализатора LSH1 (атрибут level_m в схеме 2)


def first_time(log, cond, t_from=0.0, t_to=None):
    for row in log:
        if row["t"] < t_from - 1e-9:
            continue
        if t_to is not None and row["t"] > t_to + 1e-9:
            break
        if cond(row):
            return row["t"]
    return None


def at(log, t):
    best = log[0]
    for row in log:
        if row["t"] <= t + 1e-9:
            best = row
        else:
            break
    return best


def rising_edges(log, key, t_from=0.0):
    n, prev = 0, None
    for row in log:
        v = bool(row[key])
        if row["t"] >= t_from and prev is False and v:
            n += 1
        prev = v
    return n


# ------------------------------------------------------------------ объект 1: двигатель
def motor_program() -> STProgram:
    r = synthesize(SCHEMES_DIR / "01_motor_direct.json", plcopen=False)
    assert r.ok
    (OUT / "motor_direct.st").write_text(r.st_code, encoding="utf-8")
    return STProgram(r.st_code)


def motor_sim(**starter_kw):
    prog = motor_program()
    st = MotorStarter("M1", coil="%QX0.0", aux="%IX0.0", ovl="%IX0.1", **starter_kw)
    sim = Simulation(prog, [st])
    for name, addr in (("QRun", "%QX0.0"), ("RunFb", "%IX0.0"), ("OvlOk", "%IX0.1")):
        sim.probe(name, lambda s, a=addr: s.prog.read(a))
    for p in ("State", "AlarmCode", "Alarm", "Running"):
        sim.probe_var(f"M1.{p}", p)
    sim.probe("speed", lambda s: st.speed)
    return sim, st


def s1_normal():
    sim, st = motor_sim()
    sim.pulse(0.5, "M1_Start", label="Пуск").pulse(5.0, "M1_Stop", label="Стоп")
    log = sim.run(7.0)
    t_on = first_time(log, lambda r: r["QRun"], 0.5)
    t_run = first_time(log, lambda r: r["State"] == 2, 0.5)
    t_off = first_time(log, lambda r: not r["QRun"], 5.0)
    alarm = any(r["Alarm"] for r in log)
    ok = (t_on is not None and t_on - 0.5 <= 0.02 and t_run is not None and t_run - 0.5 <= FB_TIME_MOTOR
          and t_off is not None and t_off - 5.0 <= 0.02 and at(log, 6.0)["State"] == 0 and not alarm)
    measured = (f"команда на катушку через {(t_on - 0.5) * 1000:.0f} мс, «Работа» через {(t_run - 0.5) * 1000:.0f} мс,"
                f" отключение через {(t_off - 5.0) * 1000:.0f} мс, аварий нет")
    return log, sim, ok, measured


def s2_no_feedback():
    sim, st = motor_sim()
    st.stuck_open = True
    sim.pulse(0.5, "M1_Start", label="команда «Пуск», контактор неисправен и не включается")
    log = sim.run(4.0)
    t_alarm = first_time(log, lambda r: r["Alarm"], 0.5)
    code = at(log, 3.5)["AlarmCode"]
    q_after = at(log, (t_alarm or 0) + 0.05)["QRun"]
    dt = None if t_alarm is None else t_alarm - (0.5 + FB_TIME_MOTOR)
    ok = t_alarm is not None and 0 <= dt <= 0.03 and code == 1 and not q_after
    measured = f"авария с кодом {int(code)} через {(t_alarm - 0.5):.2f} с после пуска (FbTime = {FB_TIME_MOTOR:.1f} с)"
    return log, sim, ok, measured


def s3_feedback_lost():
    sim, st = motor_sim()
    sim.pulse(0.5, "M1_Start", label="Пуск")
    sim.at(4.0, lambda s: setattr(st, "forced_open", True), "Контактор отпал")
    log = sim.run(6.0)
    t_alarm = first_time(log, lambda r: r["Alarm"], 4.0)
    code = at(log, 5.0)["AlarmCode"]
    ok = t_alarm is not None and t_alarm - 4.0 <= 0.03 and code == 2 and not at(log, 5.0)["QRun"]
    measured = f"авария с кодом {int(code)} через {(t_alarm - 4.0) * 1000:.0f} мс после отпадания контактора"
    return log, sim, ok, measured


def s4_overload():
    sim, st = motor_sim()
    sim.pulse(0.5, "M1_Start", label="Пуск")
    sim.at(4.0, lambda s: setattr(st, "tripped", True), "Тепловое реле")
    log = sim.run(6.0)
    t_alarm = first_time(log, lambda r: r["Alarm"], 4.0)
    t_off = first_time(log, lambda r: not r["QRun"], 4.0)
    code = at(log, 5.0)["AlarmCode"]
    ok = t_alarm is not None and t_alarm - 4.0 <= 0.03 and code == 3 and t_off is not None and t_off - 4.0 <= 0.03
    measured = f"авария с кодом {int(code)} и снятие команды через {(t_off - 4.0) * 1000:.0f} мс"
    return log, sim, ok, measured


def s5_reset():
    sim, st = motor_sim()
    sim.pulse(0.5, "M1_Start", label="команда «Пуск»")
    sim.at(4.0, lambda s: setattr(st, "tripped", True), "срабатывание теплового реле")
    sim.pulse(6.0, "M1_Reset", label="«Сброс» при несброшенном реле")
    sim.at(7.0, lambda s: setattr(st, "tripped", False), "тепловое реле взведено")
    sim.pulse(8.0, "M1_Reset", label="«Сброс»")
    sim.pulse(9.0, "M1_Start", label="повторный «Пуск»")
    log = sim.run(11.0)
    blocked = at(log, 6.5)["State"] == 3
    t_stop = first_time(log, lambda r: r["State"] == 0, 8.0)
    t_run = first_time(log, lambda r: r["State"] == 2, 9.0)
    ok = blocked and t_stop is not None and t_stop - 8.0 <= 0.03 and t_run is not None and t_run - 9.0 <= FB_TIME_MOTOR
    measured = (f"сброс при сработавшем реле отклонён; после взвода — «Стоп» через {(t_stop - 8.0) * 1000:.0f} мс,"
                f" повторный пуск — «Работа» через {(t_run - 9.0) * 1000:.0f} мс")
    return log, sim, ok, measured


def s6_stop_while_starting():
    sim, st = motor_sim(t_close_ms=1500)
    sim.pulse(0.5, "M1_Start", label="Пуск").pulse(1.0, "M1_Stop", label="Стоп")
    log = sim.run(4.0)
    t_stop = first_time(log, lambda r: r["State"] == 0, 1.0)
    alarm = any(r["Alarm"] for r in log)
    ok = t_stop is not None and t_stop - 1.0 <= 0.03 and not alarm and not at(log, 3.9)["QRun"]
    measured = f"состояние «Стоп» через {(t_stop - 1.0) * 1000:.0f} мс после команды, аварий нет"
    return log, sim, ok, measured


# ------------------------------------------------------------------ объект 2: насосная станция
def pump_program() -> STProgram:
    r = synthesize(SCHEMES_DIR / "02_pump_station.json", plcopen=False,
                   user_logic=(USER_LOGIC / "pump_station.st").read_text(encoding="utf-8"))
    assert r.ok, [str(d) for d in r.diagnostics]
    (OUT / "pump_station.st").write_text(r.st_code, encoding="utf-8")
    return STProgram(r.st_code)


def pump_sim():
    prog = pump_program()
    p1 = MotorStarter("M1", coil="%QX0.0", aux="%IX0.0", ovl="%IX0.1", tau_s=1.5)
    p2 = MotorStarter("M2", coil="%QX0.1", aux="%IX0.2", ovl="%IX0.3", tau_s=1.5)
    tank = Tank("T1", ai="%IW0", pumps=[(p1, 30.0), (p2, 30.0)], area_m2=0.5, level_m=1.0, inflow_m3h=18.0,
                range_lo_m=0.0, range_hi_m=2.0, h_max_m=2.5, switches=[("%IX0.4", LSH_LEVEL, "NO")])
    sim = Simulation(prog, [p1, p2, tank])
    sim.probe_var("LSH1.Q", "LSH1")
    sim.probe_var("BackupRun.Q", "BackupRun")
    sim.probe("level", lambda s: tank.level)
    sim.probe("current_ma", lambda s: tank.current_ma)
    sim.probe_var("LT1.Value", "LT1_Value")
    sim.probe_var("LT1.Status", "LT1_Status")
    sim.probe("M1_Q", lambda s: s.prog.read("%QX0.0"))
    sim.probe("M2_Q", lambda s: s.prog.read("%QX0.1"))
    for m in ("M1", "M2"):
        sim.probe_var(f"{m}.State", f"{m}_State")
        sim.probe_var(f"{m}.AlarmCode", f"{m}_AlarmCode")
    sim.probe_var("DutyPump", "DutyPump")
    sim.probe_var("LevelAlarm", "LevelAlarm")
    sim.probe("M1_speed", lambda s: p1.speed)
    sim.probe("M2_speed", lambda s: p2.speed)
    return sim, p1, p2, tank


def s7_pump_normal():
    sim, p1, p2, tank = pump_sim()
    log = sim.run(900.0)
    t_first = first_time(log, lambda r: r["M1_Q"])
    lv = [r["level"] for r in log if r["t"] >= (t_first or 0)]
    starts = rising_edges(log, "M1_Q")
    ok = (t_first is not None and min(lv) >= LEVEL_LOW - 0.05 and max(lv) <= LEVEL_HIGH + 0.05 and starts >= 2
          and not any(r["M2_Q"] for r in log) and not any(r["M1_AlarmCode"] for r in log))
    measured = (f"уровень {min(lv):.2f}…{max(lv):.2f} м при уставках {LEVEL_LOW}…{LEVEL_HIGH} м, пусков М1: {starts},"
                " резервный насос не включался, аварий нет")
    return log, sim, ok, measured


def s8_pump_failover():
    sim, p1, p2, tank = pump_sim()
    sim.at(300.0, lambda s: setattr(p1, "stuck_open", True), "отказ контактора основного насоса М1")
    log = sim.run(900.0)
    t_alarm = first_time(log, lambda r: r["M1_AlarmCode"] == 1, 300.0)
    t_m2 = first_time(log, lambda r: r["M2_State"] == 2, 300.0)
    lv_after = [r["level"] for r in log if r["t"] >= 300.0]
    m2_starts = rising_edges(log, "M2_Q", 300.0)
    ok = (t_alarm is not None and t_m2 is not None and t_m2 - t_alarm <= 1.0
          and max(lv_after) <= LEVEL_HIGH + 0.1 and m2_starts >= 2)
    measured = (f"авария М1 (код 1) на {t_alarm:.1f} с, резервный М2 в работе через {t_m2 - t_alarm:.1f} с,"
                f" максимум уровня {max(lv_after):.3f} м, пусков М2: {m2_starts}")
    return log, sim, ok, measured


def s9_wire_break():
    sim, p1, p2, tank = pump_sim()
    sim.at(400.0, lambda s: setattr(tank, "wire_break", True), "обрыв линии датчика уровня LT1")
    log = sim.run(900.0)
    t_fault = first_time(log, lambda r: r["LT1_Status"] == 1, 400.0)
    t_stop = first_time(log, lambda r: not r["M1_Q"] and not r["M2_Q"], 400.0)
    t_backup = first_time(log, lambda r: r["M1_Q"] or r["M2_Q"], (t_stop or 400.0) + 0.1)
    lv_backup = at(log, t_backup)["level"] if t_backup is not None else None
    lv_after = [r["level"] for r in log if r["t"] >= 400.0]
    held = at(log, 450.0)["LT1_Value"]
    # последнее достоверное значение — в цикле перед тем, в котором обнаружен обрыв
    before = at(log, (t_fault or 400.0) - 0.1)["LT1_Value"]
    backup_starts = rising_edges(log, "BackupRun", 400.0)
    ok = (t_fault is not None and t_fault - 400.0 <= 0.11 and at(log, 450.0)["LevelAlarm"]
          and t_stop is not None and t_stop - 400.0 <= 0.21 and abs(held - before) < 1e-9
          and t_backup is not None and lv_backup >= LSH_LEVEL - 0.01
          and max(lv_after) <= LSH_LEVEL + 0.05 and min(lv_after) >= LEVEL_LOW - 0.05)
    measured = (f"обрыв обнаружен через {(t_fault - 400.0) * 1000:.0f} мс (статус 1), регулирование по LT1 снято"
                f" через {(t_stop - 400.0) * 1000:.0f} мс, значение удерживается ({held:.3f} м);"
                f" резервная откачка по LSH1 на {t_backup:.1f} с при уровне {lv_backup:.2f} м, импульсов: {backup_starts},"
                f" уровень после обрыва {min(lv_after):.2f}…{max(lv_after):.2f} м")
    return log, sim, ok, measured


SCENARIOS = [
    ("С1", "двигатель", "штатный пуск и останов", "«Работа» не позднее FbTime; отключение за ≤ 2 цикла; без аварий",
     s1_normal),
    ("С2", "двигатель", "нет подтверждения пуска", "авария, код 1, через FbTime (+ ≤ 3 цикла); катушка обесточена",
     s2_no_feedback),
    ("С3", "двигатель", "потеря обратной связи в работе", "авария, код 2, за ≤ 3 цикла", s3_feedback_lost),
    ("С4", "двигатель", "срабатывание теплового реле", "авария, код 3, снятие команды за ≤ 3 цикла", s4_overload),
    ("С5", "двигатель", "сброс аварии", "сброс отклоняется, пока реле не взведено; затем «Стоп» и повторный пуск",
     s5_reset),
    ("С6", "двигатель", "«Стоп» во время пуска", "переход в «Стоп» за ≤ 3 цикла, без аварии", s6_stop_while_starting),
    ("С7", "насосная станция", "штатная работа 15 мин", "уровень в пределах уставок ± 0,05 м; резерв не включается",
     s7_pump_normal),
    ("С8", "насосная станция", "отказ основного насоса", "резервный насос в работе ≤ 1 с после аварии основного;"
     " уровень ≤ верхней уставки + 0,1 м", s8_pump_failover),
    ("С9", "насосная станция", "обрыв линии датчика уровня", "статус обрыва за 1 цикл; регулирование по датчику снято"
     " за ≤ 2 цикла; значение удерживается; резервная откачка по поплавку LSH1, уровень ≤ 1,85 м", s9_wire_break),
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
    write_csv(RESULTS / "i3_closed_loop.csv", rows)
    summary = {"scenarios": len(rows), "passed": sum(r["passed"] for r in rows),
               "total_cycles": sum(r["cycles"] for r in rows)}
    write_json(RESULTS / "i3_summary.json", summary)
    from i3_plots import plot_all
    plot_all(logs)
    return summary


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))

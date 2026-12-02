import pytest

from plcsynth.photo_import import drawing_tags, make_scheme, propose_channels, table_rows
from plcsynth.synth import synthesize


def signal(module, channel, label):
    return {"module": module, "channel": channel, "label": label}


def test_ocr_columns_keep_row_positions_and_unknown_channels():
    def word(text, x, y):
        return dict(text=text, x=x, y=y, w=24, h=12)
    lines = [[word("Dl1", 0, 0)], [word("DI3", 0, 48)],
             [word("Открыто", 80, 1)], [word("Закрыто", 80, 23)], [word("Авария", 80, 49)]]
    rows = table_rows(lines)
    assert rows == [("DI1", "Открыто"), ("", "Закрыто"), ("DI3", "Авария")]
    assert propose_channels(rows) == {1: "DI2"}
    assert propose_channels([rows[0], rows[1], ("DI4", "Авария")]) == {}
    assert propose_channels(rows[:2]) == {}


def test_survey_and_drawing_merge_the_same_physical_input():
    signals = [signal("A1", "DI1", "Положение")]
    links = [dict(start="SQ1", start_class="LimitSwitch", end="a1:DI1", end_class="Канал", relation="wire")]
    model = make_scheme("Проверка", signals, links, {"DI:a1": 8})
    assert model["title"] == "Проверка"
    assert len(model["devices"]) == len(model["connections"]) == 1
    result = synthesize(model, allow_unknown=True)
    assert result.ok and len(result.ir.io_vars) == 1
    assert result.ir.io_vars[0].address == "%IX8.0"
    assert drawing_tags("KM2 A1:DI1 KM2 XT4:2") == ["KM2", "A1:DI1", "XT4:2"]


def test_repeated_channels_and_overlapping_module_bases_are_reported():
    first = signal("M1", "DI8", "Обратная связь")
    with pytest.raises(ValueError, match="дважды"):
        make_scheme("Test", [first, first], [])
    second = signal("M2", "DI1", "Готовность")
    with pytest.raises(ValueError, match="пересекаются"):
        make_scheme("Test", [first, second], [], {"DI:m1": 2, "DI:m2": 2})
    model = make_scheme("Test", [first, second], [], {"DI:m2": 0})
    assert [m["base"] for m in model["modules"]] == [1, 0]
    assert "учебная" in model["title"]


def test_photo_io_does_not_invent_analog_scaling_or_output_commands():
    model = make_scheme("Test", [signal("A1", "AI1", "Температура"), signal("A1", "DO3", "Команда")], [])
    result = synthesize(model, allow_unknown=True)
    assert result.ok and not result.ir.instances
    assert {v.address for v in result.ir.io_vars} == {"%IW0", "%QX0.2"}


def test_contact_type_survives_schematic_review():
    row = dict(start="KM1", start_class="Contactor", end="A1:DI1", end_class="Канал", relation="feedback", contact="NC")
    model = make_scheme("Test", [], [row])
    assert model["connections"][0]["contact"] == "NC"
    assert model["photo_review"]["links"] == [row]

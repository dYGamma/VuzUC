import json
from pathlib import Path

import pytest

from plcsynth.synth import synthesize
from plcsynth.table_import import read_tables

ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("extension,dependency", [("pdf", "pymupdf"), ("xlsx", "openpyxl")])
def test_import_matches_motor_program(extension, dependency):
    pytest.importorskip(dependency)
    model = read_tables(ROOT / "demo" / ("motor_import." + extension))
    result = synthesize(model, allow_unknown=True)
    assert result.ok
    assert result.st_code == synthesize(ROOT / "schemes/01_motor_direct.json").st_code


def test_custom_interfaces_and_declared_base():
    path = ROOT / "demo/new_device.json"
    assert not synthesize(path).ok
    result = synthesize(path, allow_unknown=True)
    assert result.ok
    assert len(result.report["instances"]) == 1
    assert result.report["instances"][0]["fb"] == "FB_DigitalInput"
    ports = result.report["unrecognized"][0]["io"]
    assert {(p["address"], p["type"]) for p in ports} == {("%IX0.1", "BOOL"), ("%QX0.0", "BOOL")}
    assert all(f"{p['name']} AT {p['address']}" in result.st_code for p in ports)
    assert "DZ1_DO :=" not in result.st_code


def test_custom_class_preserves_validation():
    data = json.loads((ROOT / "demo/new_device.json").read_text("utf8"))
    data["devices"][1]["base_class"] = "Unregistered"
    assert not synthesize(data, allow_unknown=True).ok
    del data["devices"][1]["base_class"]
    data["connections"][1]["from"] = "DO1.40"
    assert not synthesize(data, allow_unknown=True).ok

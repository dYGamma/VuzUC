"""Прогон всех опытов: И1, И2 (с расширением библиотеки), И3 (объекты 1–9), И4, И5, И6.

Результаты — в папке results/; сводка — results/summary.json.
"""
from __future__ import annotations

import json
import sys

import i1_i2_correctness_coverage
import i2_extension
import i3_closed_loop
import i3_objects
import i4_effort
import i5_error_injection
import i6_scalability
from common import RESULTS, write_json

if __name__ == "__main__":
    summary = {
        "i1_i2": i1_i2_correctness_coverage.run(),
        "i2_extension": i2_extension.run(),
        "i3": i3_closed_loop.run(),
        "i3_objects": i3_objects.run(),
        "i4": i4_effort.run(),
        "i5": i5_error_injection.run(),
        # --skip-i6: оставить прежний прогон И6 (замеры времени), если код синтеза не менялся
        "i6": (json.loads((RESULTS / "i6_summary.json").read_text(encoding="utf-8"))
               if "--skip-i6" in sys.argv else i6_scalability.run()),
    }
    write_json(RESULTS / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2)[:3000])

"""Run the full suite and write a readable report (+ PNG screenshot if Pillow is installed).

    python run_report.py            -> test-report.txt (+ docs/test-report.png)
"""
import sys
import time
import unittest
from datetime import datetime

from stockres.locale_in import format_datetime


class _Result(unittest.TextTestResult):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.rows = []
        self._t0 = 0.0

    def startTest(self, test):
        self._t0 = time.perf_counter()
        super().startTest(test)

    def _log(self, test, status):
        self.rows.append((status, test.__class__.__name__, test._testMethodName,
                          time.perf_counter() - self._t0))

    def addSuccess(self, test):
        super().addSuccess(test); self._log(test, "PASS")

    def addFailure(self, test, err):
        super().addFailure(test, err); self._log(test, "FAIL")

    def addError(self, test, err):
        super().addError(test, err); self._log(test, "ERROR")


def main() -> int:
    suite = unittest.defaultTestLoader.discover("tests", top_level_dir=".")
    t0 = time.perf_counter()
    runner = unittest.TextTestRunner(resultclass=_Result, stream=open("/dev/null", "w") if sys.platform != "win32" else None, verbosity=0)
    res = runner.run(suite)
    elapsed = time.perf_counter() - t0

    lines = ["STOCK RESERVATION MODULE - TEST REPORT",
             f"Run at : {format_datetime(time.time())}",
             f"Python : {sys.version.split()[0]}", "=" * 86]
    group = None
    for status, cls, name, dt in sorted(res.rows, key=lambda r: (r[1], r[2])):
        if cls != group:
            group = cls
            lines.append(f"\n{cls}")
        mark = "\u2713" if status == "PASS" else "\u2717"
        lines.append(f"  {mark} {name:<62} {dt*1000:8.1f} ms")
    passed = sum(1 for r in res.rows if r[0] == "PASS")
    lines += ["", "=" * 86,
              f"Ran {res.testsRun} tests in {elapsed:.2f}s  |  passed: {passed}  "
              f"failed: {len(res.failures)}  errors: {len(res.errors)}",
              "RESULT: " + ("ALL TESTS PASSED" if res.wasSuccessful() else "FAILURES PRESENT")]
    text = "\n".join(lines)
    lines = text.split("\n")  # flatten embedded newlines for rendering
    print(text)
    open("test-report.txt", "w", encoding="utf-8").write(text + "\n")

    try:
        from PIL import Image, ImageDraw, ImageFont
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 15)
        bold = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 15)
        lh, pad = 21, 24
        width = 1000
        img = Image.new("RGB", (width, pad * 2 + lh * (len(lines) + 1)), "#0d1117")
        d = ImageDraw.Draw(img)
        y = pad
        for ln in lines:
            color, f = "#c9d1d9", font
            if "\u2713" in ln: color = "#3fb950"
            if "\u2717" in ln or "FAILURES" in ln: color = "#f85149"
            if ln.startswith("RESULT") or ln.startswith("STOCK"): f, color = bold, ("#3fb950" if res.wasSuccessful() else "#f85149") if ln.startswith("RESULT") else "#58a6ff"
            if ln.startswith("Test"): f, color = bold, "#d2a8ff"
            d.text((pad, y), ln, fill=color, font=f)
            y += lh
        import os
        os.makedirs("docs", exist_ok=True)
        img.save("docs/test-report.png")
        print("\nScreenshot saved: docs/test-report.png")
    except ImportError:
        print("\n(Pillow not installed - skipped PNG; take a screenshot of the terminal instead.)")
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())

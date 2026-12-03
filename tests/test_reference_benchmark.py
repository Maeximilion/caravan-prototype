import csv
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "automation"))

import run_reference_benchmark as benchmark


class ReferenceBenchmarkTest(unittest.TestCase):
    def test_settled_window_with_unreal_csv_footer(self):
        header = ["FrameTime", "GameThreadTime", "RenderThreadTime", "RHIThreadTime",
                  "GPUTime", "RHI/DrawCalls"]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "frames.csv"
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.writer(stream)
                writer.writerow(header[:5])
                writer.writerows([duration, 1, 2, 3, 4, 5] for duration in (200, 200, 20, 30, 40, 60, 200))
                writer.writerow(header)
                writer.writerow(["[HasHeaderRowAtEnd]", "[platform]", "Windows"])
            with patch.multiple(benchmark, WARMUP=2, SAMPLE=4, CAPTURE=7):
                result = benchmark.summarize_csv(path)

        self.assertAlmostEqual(result["mean_fps"], 1000 / 37.5)
        self.assertEqual(result["p95_ms"], 60)
        self.assertEqual(result["p99_ms"], 60)
        self.assertAlmostEqual(result["one_percent_low_fps"], 1000 / 60)
        self.assertEqual(result["over_33_3_ms"], 2)
        self.assertEqual(result["over_50_ms"], 1)
        self.assertEqual(result["median"]["RHI/DrawCalls"], 5)

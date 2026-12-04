import csv
import tempfile
import unittest
from pathlib import Path

from analyze import HEADER, SUS_FIELDS, load_runs, metric_row, signed_rank

TEMPLATE = Path(__file__).with_name("measurements.template.csv")


class AnalysisTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "measurements.csv"
        self.base = {
            "participant_id": "P01",
            "order": "manual_first",
            "inspection_experience": "no",
            "smartphone_confidence": "high",
        }

    def write_runs(self, *runs: dict[str, str | int]) -> None:
        with TEMPLATE.open(newline="", encoding="utf-8") as source:
            header = next(csv.reader(source))
        self.assertEqual(set(header), HEADER)
        with self.path.open("w", newline="", encoding="utf-8-sig") as output:
            writer = csv.DictWriter(output, fieldnames=header)
            writer.writeheader()
            writer.writerows(self.base | run for run in runs)

    def test_summarizes_paired_runs_and_excludes_incorrect_lookup(self) -> None:
        answers = dict(zip(SUS_FIELDS, [5, 1] * 5, strict=True))
        self.write_runs(
            dict(
                method="manual",
                inspection_s=90,
                report_s=60,
                wrong_photo=1,
                missing_photo=0,
                missed_defect=2,
                lookup_s=180,
                lookup_correct=2,
            ),
            dict(method="inspecto", inspection_s=50, report_s=10, lookup_s=25, lookup_correct=3) | answers,
        )
        participants, orders = load_runs(self.path)
        pair = participants["P01"]
        self.assertEqual(orders["manual_first"], 1)
        self.assertEqual(pair["manual"]["total_s"], 150)
        self.assertEqual(pair["manual"]["association_errors"], 3)
        self.assertEqual(pair["inspecto"]["sus"], 100)
        self.assertNotIn("correct_lookup_s", pair["manual"])
        self.assertEqual(metric_row("Поиск", "correct_lookup_s", participants, True), "| Поиск | 0 | — | — | — | — | — |")

    def test_preserves_missing_measurements_and_real_zeroes(self) -> None:
        self.write_runs(dict(method="manual", report_s=0), dict(method="inspecto", sus_1=4))
        participants, _ = load_runs(self.path)
        pair = participants["P01"]
        self.assertEqual(pair["manual"]["report_s"], 0)
        self.assertNotIn("total_s", pair["manual"])
        self.assertNotIn("sus", pair["inspecto"])

    def test_rejects_duplicate_wrong_range_and_inconsistent_metadata(self) -> None:
        for invalid, expected in (
            (dict(method="manual"), "повторно"),
            (dict(method="inspecto", lookup_correct=4), "lookup_correct"),
            (dict(method="inspecto", wrong_photo=1), "счётчика ошибок"),
            (dict(method="inspecto", sus_1=6), "sus_1"),
            (dict(method="inspecto", order="inspecto_first"), "расходятся"),
        ):
            with self.subTest(invalid=invalid):
                self.write_runs(dict(method="manual"), invalid)
                with self.assertRaisesRegex(ValueError, expected):
                    load_runs(self.path)

    def test_rejects_an_empty_template_and_a_missing_partner(self) -> None:
        with self.assertRaisesRegex(ValueError, "нет замеров"):
            load_runs(TEMPLATE)
        self.write_runs(dict(method="manual"))
        with self.assertRaisesRegex(ValueError, "нужны обе строки"):
            load_runs(self.path)

    def test_exact_p_with_equal_ranks_and_zero_differences(self) -> None:
        self.assertEqual(signed_rank([2, -2, 4, 0]), (0.75, 0.5))
        self.assertEqual(signed_rank([0, 0]), (1, 0))
        self.assertEqual(signed_rank([4] * 6), (0.03125, 1))
        self.assertEqual(signed_rank([-4] * 6), (0.03125, -1))

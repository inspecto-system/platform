import csv
import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from estimate import main

EXAMPLES = Path(__file__).parent / "examples"


class EstimateCliTest(unittest.TestCase):
    def run_estimate(self, name, request_changes=None, change_prices=None):
        request = json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))
        if request_changes is not None:
            request_changes(request)
        with tempfile.TemporaryDirectory() as directory:
            request_path = Path(directory) / "request.json"
            request_path.write_text(json.dumps(request), encoding="utf-8-sig")
            price_path = EXAMPLES / "prices.csv"
            if change_prices is not None:
                with price_path.open(encoding="utf-8", newline="") as file:
                    reader = csv.DictReader(file)
                    names = reader.fieldnames
                    rows = change_prices(list(reader))
                price_path = Path(directory) / "prices.csv"
                with price_path.open("w", encoding="utf-8-sig", newline="") as file:
                    writer = csv.DictWriter(file, names)
                    writer.writeheader()
                    writer.writerows(rows)
            output = io.StringIO()
            with redirect_stdout(output):
                self.assertEqual(main(["--request", str(request_path), "--prices", str(price_path)]), 0)
        return json.loads(output.getvalue())

    def test_plaster_charges_one_package_and_applies_order_minimum(self):
        result = self.run_estimate("plaster")
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["materials"][0]["needed"], "0.160")
        self.assertEqual(result["materials"][0]["quantity"], "1")
        self.assertEqual(result["materials"][1]["status"], "in_stock")
        self.assertEqual(result["subtotal_breakdown"]["low"]["labor"], "1500.00")
        self.assertEqual(result["total"], {"low": "1830.00", "high": "1840.00"})

    def test_wallpaper_pattern_requires_two_rolls_and_one_pack_of_glue(self):
        result = self.run_estimate("wallpaper")
        self.assertEqual(result["materials"][0]["needed"], "4")
        self.assertEqual([line["quantity"] for line in result["materials"]], ["2", "1"])
        self.assertEqual(result["total"], {"low": "8959.00", "high": "8959.00"})

    def test_one_panel_can_use_existing_compatible_stock(self):
        def change(request):
            request["scenario"] = "wallpaper_panel"
            request["measurements"]["width_mm"] = 1060
            request["supplies"]["stock_panels"] = 1

        result = self.run_estimate("wallpaper", change)
        self.assertEqual(result["materials"][0]["status"], "in_stock")
        self.assertEqual(result["total"], {"low": "1206.00", "high": "1206.00"})

    def test_missing_price_does_not_use_a_different_offer(self):
        def change(rows):
            return [row if row["code"] != "glue" else {**row, "offer": "other-shop"} for row in rows]

        result = self.run_estimate("wallpaper", change_prices=change)
        self.assertEqual(result["status"], "incomplete")
        self.assertEqual(result["missing"], ["glue"])
        self.assertEqual(result["priced_subtotal"], {"low": "8760.00", "high": "8760.00"})
        self.assertIsNone(result["total"])

    def test_expired_price_and_wrong_unit_are_excluded(self):
        def change(rows):
            by_code = {"glue": {"observed_on": "2026-12-01", "valid_until": "2026-12-01"},
                       "wallpaper": {"unit": "m2"}}
            return [{**row, **by_code.get(row["code"], {})} for row in rows]

        result = self.run_estimate("wallpaper", change_prices=change)
        self.assertIsNone(result["total"])
        self.assertEqual([line["status"] for line in result["materials"]],
                         ["unit_mismatch", "price_outside_validity"])

    def test_measurement_that_cannot_fit_a_roll_is_rejected(self):
        def change(request):
            request["measurements"]["roll_length_mm"] = 3100

        error = io.StringIO()
        with redirect_stderr(error), self.assertRaises(SystemExit) as failure:
            self.run_estimate("wallpaper", change)
        self.assertEqual(failure.exception.code, 2)
        self.assertIn("one cut does not fit the selected roll", error.getvalue())


if __name__ == "__main__":
    unittest.main()

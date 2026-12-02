"""Calculate an offline repair estimate from confirmed measurements and a local price list."""

import argparse
import csv
import json
import sys
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, DecimalException
from pathlib import Path

ZERO = Decimal(0)
ONE = Decimal(1)
CENTS = Decimal("0.01")
PRICE_COLUMNS = {
    "city", "offer", "code", "unit", "low", "high", "source", "observed_on", "valid_until",
}


def number(value, name, minimum=ZERO):
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise ValueError(f"{name} must be a number")
    try:
        result = Decimal(value)
    except DecimalException as error:
        raise ValueError(f"{name} must be a number") from error
    if not result.is_finite() or not minimum <= result <= 1_000_000_000:
        raise ValueError(f"{name} must be between {minimum} and 1000000000")
    if result.as_tuple().exponent < -6:
        raise ValueError(f"{name} can have up to six decimal places")
    return result


def field_text(value, name):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonempty text")
    return value.strip()


def require_fields(data, required, optional=()):
    if not isinstance(data, dict):
        raise ValueError("expected a JSON object")
    missing = set(required) - data.keys()
    extra = data.keys() - set(required) - set(optional)
    if missing or extra:
        raise ValueError(f"missing fields: {sorted(missing)}; unexpected fields: {sorted(extra)}")


def ceil(value):
    return value.to_integral_value(rounding=ROUND_CEILING)


@dataclass(frozen=True)
class Price:
    unit: str
    low: Decimal
    high: Decimal
    source: str
    observed_on: date
    valid_until: date


@dataclass(frozen=True)
class Item:
    code: str
    unit: str
    quantity: Decimal
    needed: Decimal | None = None
    needed_unit: str | None = None


def read_prices(path):
    prices = {}
    with path.open(encoding="utf-8-sig", newline="") as file:
        reader = csv.DictReader(file, strict=True)
        columns = reader.fieldnames or []
        if set(columns) != PRICE_COLUMNS or len(columns) != len(PRICE_COLUMNS):
            raise ValueError(f"price CSV needs these columns: {', '.join(sorted(PRICE_COLUMNS))}")
        for row in reader:
            try:
                if None in row:
                    raise ValueError("too many columns")
                key = (
                    field_text(row["city"], "city").casefold(),
                    field_text(row["offer"], "offer"),
                    field_text(row["code"], "code"),
                )
                price = Price(
                    field_text(row["unit"], "unit"),
                    number(row["low"], "low"),
                    number(row["high"], "high"),
                    field_text(row["source"], "source"),
                    date.fromisoformat(field_text(row["observed_on"], "observed_on")),
                    date.fromisoformat(field_text(row["valid_until"], "valid_until")),
                )
                if price.high < price.low or price.valid_until < price.observed_on or key in prices:
                    raise ValueError("reversed range, reversed dates or duplicate city/offer/code")
                prices[key] = price
            except ValueError as error:
                raise ValueError(f"price CSV line {reader.line_num}: {error}") from error
    return prices


def pack(code, needed, needed_unit, supplies):
    require_fields(supplies, ("capacity",), ("available",))
    capacity = number(supplies["capacity"], f"{code}.capacity", Decimal("0.000001"))
    available = number(supplies.get("available", 0), f"{code}.available")
    return Item(code, "pack", ceil(max(ZERO, needed - available) / capacity), needed, needed_unit)


def plaster_items(measurements, supplies):
    require_fields(
        measurements,
        ("width_mm", "height_mm", "depth_mm", "finish_area_m2", "filler_kg_per_m2_mm", "paint_coats"),
    )
    require_fields(supplies, ("filler", "primer", "paint"))
    width = number(measurements["width_mm"], "width_mm", ONE)
    height = number(measurements["height_mm"], "height_mm", ONE)
    depth = number(measurements["depth_mm"], "depth_mm", ONE)
    repair_area = width * height / 1_000_000
    finish_area = number(measurements["finish_area_m2"], "finish_area_m2", repair_area)
    rate = number(measurements["filler_kg_per_m2_mm"], "filler_kg_per_m2_mm", Decimal("0.000001"))
    coats = number(measurements["paint_coats"], "paint_coats", ONE)
    if coats != int(coats):
        raise ValueError("paint_coats must be a whole number")
    return (
        [
            Item("plaster_prepare", "m2", repair_area),
            Item("plaster_fill", "m2", repair_area),
            Item("plaster_finish", "m2", finish_area),
        ],
        [
            pack("filler", repair_area * depth * rate, "kg", supplies["filler"]),
            pack("primer", finish_area, "m2", supplies["primer"]),
            pack("paint", finish_area * coats, "m2", supplies["paint"]),
        ],
    )


def wallpaper_items(scenario, measurements, supplies):
    require_fields(
        measurements,
        ("width_mm", "height_mm", "roll_width_mm", "roll_length_mm"),
        ("trim_mm", "repeat_mm", "cut_length_mm"),
    )
    require_fields(supplies, ("glue",), ("stock_panels",))
    width = number(measurements["width_mm"], "width_mm", ONE)
    height = number(measurements["height_mm"], "height_mm", ONE)
    roll_width = number(measurements["roll_width_mm"], "roll_width_mm", ONE)
    roll_length = number(measurements["roll_length_mm"], "roll_length_mm", ONE)
    trim = number(measurements.get("trim_mm", 0), "trim_mm")
    repeat = number(measurements.get("repeat_mm", 0), "repeat_mm")
    cut = height + trim
    if repeat:
        cut = ceil(cut / repeat) * repeat
    manual_cut = "cut_length_mm" in measurements
    if manual_cut:
        cut = number(measurements["cut_length_mm"], "cut_length_mm", height + trim)
    stock = number(supplies.get("stock_panels", 0), "stock_panels")
    if stock != int(stock):
        raise ValueError("stock_panels must be a whole number")
    panels_needed = ceil(width / roll_width)
    if scenario == "wallpaper_panel" and panels_needed != ONE:
        raise ValueError("a replacement panel cannot be wider than one roll")
    panels_to_buy = max(ZERO, panels_needed - stock)
    per_roll = roll_length // cut
    if panels_to_buy and per_roll == ZERO:
        raise ValueError("one cut does not fit the selected roll")
    rolls = ceil(panels_to_buy / per_roll) if panels_to_buy else ZERO
    area = width * height / 1_000_000
    hanging_code = "wallpaper_hang_matched" if repeat or manual_cut else "wallpaper_hang_plain"
    return (
        [Item("wallpaper_remove", "m2", area), Item(hanging_code, "m2", area)],
        [Item("wallpaper", "roll", rolls, panels_needed, "panel"), pack("glue", area, "m2", supplies["glue"])],
    )


def amount(value):
    return value.quantize(CENTS, rounding=ROUND_HALF_UP)


def describe_price(item, offer, price, on_date):
    line = {"code": item.code, "offer": offer, "unit": item.unit, "quantity": item.quantity}
    if item.needed is not None:
        line.update(needed=item.needed, needed_unit=item.needed_unit)
    if item.quantity == ZERO:
        line.update(status="in_stock", low=ZERO, high=ZERO)
    elif price is None:
        line["status"] = "missing_price"
    elif price.unit != item.unit:
        line.update(status="unit_mismatch", price_unit=price.unit)
    elif not price.observed_on <= on_date <= price.valid_until:
        line["status"] = "price_outside_validity"
    else:
        line.update(
            status="priced", low=amount(item.quantity * price.low), high=amount(item.quantity * price.high)
        )
    if price is not None:
        line.update(
            source=price.source,
            observed_on=price.observed_on.isoformat(),
            valid_until=price.valid_until.isoformat(),
            unit_low=price.low,
            unit_high=price.high,
        )
    return line


def estimate(request, prices):
    require_fields(
        request, ("scenario", "city", "as_of", "labor_offer", "material_offer", "measurements", "supplies")
    )
    scenario = request["scenario"]
    city = field_text(request["city"], "city")
    on_date = date.fromisoformat(field_text(request["as_of"], "as_of"))
    labor_offer = field_text(request["labor_offer"], "labor_offer")
    material_offer = field_text(request["material_offer"], "material_offer")
    if scenario == "plaster":
        labor, materials = plaster_items(request["measurements"], request["supplies"])
    elif scenario in ("wallpaper_panel", "wallpaper_wall"):
        labor, materials = wallpaper_items(scenario, request["measurements"], request["supplies"])
    else:
        raise ValueError("scenario must be plaster, wallpaper_panel or wallpaper_wall")

    def price_line(item, offer):
        price = prices.get((city.casefold(), offer, item.code))
        return describe_price(item, offer, price, on_date)

    work = [price_line(item, labor_offer) for item in labor]
    purchases = [price_line(item, material_offer) for item in materials]
    minimum = price_line(Item("minimum_order", "order", ONE), labor_offer)
    visit = price_line(Item("visit", "visit", ONE), labor_offer)
    missing = [line["code"] for line in [*work, *purchases, minimum, visit] if "low" not in line]
    totals = {}
    for bound in ("low", "high"):
        totals[bound] = {
            "labor": max(sum((line.get(bound, ZERO) for line in work), ZERO), minimum.get(bound, ZERO)),
            "materials": sum((line.get(bound, ZERO) for line in purchases), ZERO),
            "visit": visit.get(bound, ZERO),
        }
    subtotal = {bound: sum(parts.values()) for bound, parts in totals.items()}
    return {
        "scenario": scenario,
        "city": city,
        "as_of": on_date.isoformat(),
        "currency": "RUB",
        "status": "incomplete" if missing else "complete",
        "missing": missing,
        "labor": work,
        "materials": purchases,
        "minimum_order": minimum,
        "visit": visit,
        "priced_subtotal": subtotal,
        "subtotal_breakdown": totals,
        "total": None if missing else subtotal,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prices", type=Path, required=True, help="UTF-8 price CSV")
    parser.add_argument("--request", type=Path, required=True, help="UTF-8 estimate request JSON")
    args = parser.parse_args(argv)
    try:
        request = json.loads(args.request.read_text(encoding="utf-8-sig"), parse_float=Decimal)
        result = estimate(request, read_prices(args.prices))
    except (OSError, ValueError, DecimalException, csv.Error) as error:
        parser.exit(2, f"error: {error}\n")
    print(json.dumps(result, indent=2, ensure_ascii=False, default=lambda value: format(value, "f")))
    return 0


if __name__ == "__main__":
    sys.exit(main())

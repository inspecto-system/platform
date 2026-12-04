"""Summarize paired T-702 measurements from the local CSV."""

import argparse
import csv
import re
from collections import Counter, defaultdict
from itertools import groupby
from pathlib import Path
from statistics import median, quantiles

METADATA = {
    "order": {"manual_first", "inspecto_first"},
    "inspection_experience": {"yes", "no"},
    "smartphone_confidence": {"low", "medium", "high"},
}
METHODS = ("manual", "inspecto")
ERROR_FIELDS = ("wrong_photo", "missing_photo", "missed_defect")
SUS_FIELDS = tuple(f"sus_{number}" for number in range(1, 11))
BOUNDS = {
    "inspection_s": (0, None),
    "report_s": (0, None),
    **dict.fromkeys(ERROR_FIELDS, (0, 12)),
    "lookup_s": (0, 180),
    "lookup_correct": (0, 3),
    **dict.fromkeys(SUS_FIELDS, (1, 5)),
}
HEADER = {"participant_id", "method", *METADATA, *BOUNDS}
PRIMARY_METRICS = {
    "total_s": "H1. Осмотр и отчёт, с",
    "association_errors": "H2. Ошибки сопоставления",
    "correct_lookup_s": "H3. Поиск с 3 правильными ответами, с",
}
DESCRIPTIVE_METRICS = {
    "inspection_s": "Осмотр, с",
    "report_s": "Подготовка PDF, с",
    "wrong_photo": "Чужое фото",
    "missing_photo": "Без фото",
    "missed_defect": "Пропущенные дефекты",
    "lookup_correct": "Верные ответы из 3",
}

type Metrics = dict[str, int | float]
type Participants = dict[str, dict[str, Metrics]]


def read_numbers(row: dict[str, str]) -> dict[str, int]:
    values = {}
    for field, (minimum, maximum) in BOUNDS.items():
        value = row[field].strip()
        if not value:
            continue
        if not re.fullmatch(r"[0-9]+", value):
            raise ValueError(f"{field}: ожидается целое число")
        number = int(value)
        if number < minimum or (maximum is not None and number > maximum):
            raise ValueError(f"{field}: недопустимое значение {number}")
        values[field] = number
    return values


def add_report_metrics(metrics: Metrics, numbers: dict[str, int]) -> None:
    if {"inspection_s", "report_s"} <= numbers.keys():
        metrics["total_s"] = numbers["inspection_s"] + numbers["report_s"]

    errors = numbers.keys() & set(ERROR_FIELDS)
    if not errors:
        return
    if len(errors) != len(ERROR_FIELDS):
        raise ValueError("три счётчика ошибок заполняются вместе")
    total = sum(numbers[field] for field in ERROR_FIELDS)
    if total > 12:
        raise ValueError("сумма ошибок превышает 12 эталонных дефектов")
    metrics["association_errors"] = total


def add_lookup_metric(metrics: Metrics, numbers: dict[str, int]) -> None:
    has_time = "lookup_s" in numbers
    if has_time != ("lookup_correct" in numbers):
        raise ValueError("lookup_s и lookup_correct заполняются вместе")
    if has_time and numbers["lookup_correct"] == 3:
        metrics["correct_lookup_s"] = numbers["lookup_s"]


def add_sus_metric(metrics: Metrics, numbers: dict[str, int], method: str) -> None:
    answers = numbers.keys() & set(SUS_FIELDS)
    if method == "manual" and answers:
        raise ValueError("SUS заполняется только после Inspecto")
    if len(answers) == len(SUS_FIELDS):
        scores = [numbers[field] for field in SUS_FIELDS]
        odd = sum(score - 1 for score in scores[::2])
        even = sum(5 - score for score in scores[1::2])
        metrics["sus"] = 2.5 * (odd + even)


def read_run(row: dict[str, str]) -> tuple[str, str, tuple[str, ...], Metrics]:
    if None in row or None in row.values():
        raise ValueError("число полей не совпадает с заголовком")
    participant = row["participant_id"].strip()
    if not re.fullmatch(r"P[0-9]{2}", participant):
        raise ValueError("participant_id: ожидается код вида P01")
    method = row["method"].strip()
    if method not in METHODS:
        raise ValueError("method: ожидается manual или inspecto")
    for field, allowed in METADATA.items():
        if row[field].strip() not in allowed:
            raise ValueError(f"{field}: ожидается {', '.join(sorted(allowed))}")
    numbers = read_numbers(row)
    metrics: Metrics = dict(numbers)
    add_report_metrics(metrics, numbers)
    add_lookup_metric(metrics, numbers)
    add_sus_metric(metrics, numbers, method)
    return participant, method, tuple(row[field].strip() for field in METADATA), metrics


def load_runs(path: Path) -> tuple[Participants, Counter[str]]:
    participants: Participants = defaultdict(dict)
    metadata: dict[str, tuple[str, ...]] = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        fields = reader.fieldnames or []
        if len(fields) != len(HEADER) or set(fields) != HEADER:
            raise ValueError("заголовок CSV должен совпадать с шаблоном, разделитель — запятая")
        for row in reader:
            try:
                participant, method, profile, metrics = read_run(row)
                if method in participants[participant]:
                    raise ValueError(f"способ {method} записан повторно для {participant}")
                if metadata.setdefault(participant, profile) != profile:
                    raise ValueError(f"у {participant} расходятся сведения между способами")
                participants[participant][method] = metrics
            except ValueError as exc:
                raise ValueError(f"строка {reader.line_num}: {exc}") from exc

    if not participants:
        raise ValueError("в CSV пока нет замеров")
    incomplete = [participant for participant, runs in participants.items() if len(runs) != len(METHODS)]
    if incomplete:
        raise ValueError(f"нужны обе строки, даже если один способ прервался: {', '.join(incomplete)}")
    return participants, Counter(profile[0] for profile in metadata.values())


def signed_rank(differences: list[float]) -> tuple[float, float]:
    """Return the two-sided sign-permutation p and signed rank-biserial effect."""
    ranks = []
    positive = 0
    nonzero = sorted((value for value in differences if value), key=abs)
    for _, values in groupby(nonzero, key=abs):
        tied = list(values)
        # Double midranks to keep the permutation sums exact integers.
        rank = 2 * len(ranks) + len(tied) + 1
        ranks.extend([rank] * len(tied))
        positive += rank * sum(value > 0 for value in tied)
    total = sum(ranks)
    if not total:
        return 1.0, 0.0

    counts = Counter({0: 1})
    for rank in ranks:
        counts.update({subtotal + rank: count for subtotal, count in counts.items()})
    observed = abs(2 * positive - total)
    extreme = sum(count for subtotal, count in counts.items() if abs(2 * subtotal - total) >= observed)
    return extreme / counts.total(), (2 * positive - total) / total


def describe(values: list[float]) -> str:
    if not values:
        return "—"
    lower, _, upper = quantiles(values, method="inclusive") if len(values) > 1 else [values[0]] * 3
    return f"{median(values):g} / {upper - lower:g}"


def metric_row(title: str, metric: str, participants: Participants, test: bool) -> str:
    pairs = [
        (runs["manual"][metric], runs["inspecto"][metric])
        for runs in participants.values()
        if all(metric in runs[method] for method in METHODS)
    ]
    manual = [left for left, _ in pairs]
    inspecto = [right for _, right in pairs]
    differences = [left - right for left, right in pairs]
    p_and_effect = "— | —"
    if test and pairs:
        p, effect = signed_rank(differences)
        p_and_effect = f"{p:.4g} | {effect:.3f}"
    return (
        f"| {title} | {len(pairs)} | {describe(manual)} | {describe(inspecto)} | "
        f"{describe(differences)} | {p_and_effect} |"
    )


def show_summary(participants: Participants, orders: Counter[str]) -> None:
    print(f"Участников: {len(participants)}.")
    print(f"Сначала ручной способ: {orders['manual_first']}. Сначала Inspecto: {orders['inspecto_first']}.")
    if len(participants) < 5:
        print("Пробная выборка: по протоколу нужны замеры 5–8 участников.")
    print("\nМедиана / межквартильный размах. Разность = ручной минус Inspecto.\n")
    print("| Показатель | Пар | Ручной | Inspecto | Разность | p | Размер эффекта |")
    print("| --- | --- | --- | --- | --- | --- | --- |")
    for metric, title in (PRIMARY_METRICS | DESCRIPTIVE_METRICS).items():
        print(metric_row(title, metric, participants, metric in PRIMARY_METRICS))

    sus = [runs["inspecto"]["sus"] for runs in participants.values() if "sus" in runs["inspecto"]]
    print(f"\nH4. SUS, полных анкет: {len(sus)} из {len(participants)}.")
    if sus:
        print(f"Медиана / межквартильный размах: {describe(sus)}. Ориентир медианы: 70 из 100.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("measurements", type=Path, help="filled local CSV")
    args = parser.parse_args()
    try:
        participants, orders = load_runs(args.measurements)
    except (OSError, ValueError, csv.Error) as exc:
        parser.exit(2, f"Ошибка: {exc}\n")
    show_summary(participants, orders)


if __name__ == "__main__":
    main()

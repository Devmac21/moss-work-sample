"""Recompute and check the Census task using transcribed official table values."""

import json
from decimal import Decimal
from pathlib import Path


# Table A resident counts and Table C1 seats, with 2010 before 2020 in each pair.
CENSUS_ROWS = {
    "California": (37_253_956, 39_538_223, 53, 52),
    "Colorado": (5_029_196, 5_773_714, 7, 8),
    "Florida": (18_801_310, 21_538_187, 27, 28),
    "Illinois": (12_830_632, 12_812_508, 18, 17),
    "New York": (19_378_102, 20_201_249, 27, 26),
    "Texas": (25_145_561, 29_145_505, 36, 38),
    "Utah": (2_763_885, 3_271_616, 4, 4),
    "West Virginia": (1_852_994, 1_793_716, 3, 2),
}


def expected_rows():
    rows = {}
    for state, (pop_2010, pop_2020, seats_2010, seats_2020) in CENSUS_ROWS.items():
        change = pop_2020 - pop_2010
        growth = (Decimal(100 * change) / pop_2010).quantize(Decimal("0.01"))
        rows[state] = {
            "resident_2010": pop_2010,
            "resident_2020": pop_2020,
            "population_change": change,
            "growth_percent": growth,
            "seats_2010": seats_2010,
            "seats_2020": seats_2020,
            "seat_change": seats_2020 - seats_2010,
        }
    return rows


def rank(rows, field):
    return sorted(rows, key=lambda state: rows[state][field], reverse=True)[:3]


def score_census(output):
    expected = expected_rows()
    state_order = [row["state"] for row in output.get("rows", [])]
    observed = {row["state"]: row for row in output.get("rows", [])}
    aggregates = {
        "top_three_numeric": rank(expected, "population_change"),
        "top_three_percent": rank(expected, "growth_percent"),
        "grew_but_lost_seat": [
            state for state, row in expected.items() if row["population_change"] > 0 and row["seat_change"] < 0
        ],
        "combined_population_change": sum(row["population_change"] for row in expected.values()),
        "net_seat_change": sum(row["seat_change"] for row in expected.values()),
    }

    def compare(field, actual, target):
        comparable = Decimal(str(actual)) if isinstance(actual, float) else actual
        return field, actual, target, type(actual) is not bool and comparable == target

    row_scores = [
        compare(f"{state}.{field}", observed.get(state, {}).get(field), target)
        for state, row in expected.items()
        for field, target in row.items()
    ]
    aggregate_scores = [compare(field, output.get(field), target) for field, target in aggregates.items()]
    return state_order == list(expected), row_scores, aggregate_scores


if __name__ == "__main__":
    task_file = Path(__file__).with_name("extended-tasks.json")
    recorded = json.loads(task_file.read_text())["hard"]["portal_result"]
    same_order, rows, aggregates = score_census(recorded.get("output") or {})
    print(f"State order matches: {same_order}")
    print(f"Row values: {sum(match for _, _, _, match in rows)}/{len(rows)}")
    print(f"Aggregate values: {sum(match for _, _, _, match in aggregates)}/{len(aggregates)}")
    for field, value, expected, match in rows + aggregates:
        if not match:
            print(f"{field}: observed {value!r}, expected {expected!s}")

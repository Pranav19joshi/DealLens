"""The engine must match tests/reference.xlsx, which does the same math in Excel."""

from functools import reduce
from pathlib import Path

import pytest
from openpyxl import load_workbook

from deallens.engine.peer_filter import filter_peers
from deallens.engine.valuation import value_company
from deallens.schemas import Financials

SHEET = Path(__file__).parent / "reference.xlsx"
CASES = ["Base", "Thin EBITDA", "Odd tax", "Mixed peers"]


def read_case(name):
    """Split a tab into its sections: {section title: rows}."""
    sections, rows = {}, None
    for row in load_workbook(SHEET, data_only=True)[name].iter_rows(min_row=4, values_only=True):
        if row[0] is None:
            rows = None
        elif rows is None:
            rows = sections.setdefault(row[0], [])
        else:
            rows.append(row)
    return sections


def lookup(obj, path):
    def step(current, key):
        if current is None:
            return None
        return current[int(key)] if key.isdigit() else getattr(current, key)

    return reduce(step, path.split("."), obj)


@pytest.mark.parametrize("name", CASES)
def test_engine_matches_excel(name, make_fin, make_candidate, assumptions, inr):
    sections = read_case(name)
    inputs = {row[2]: row[1] for row in sections["Financials (INR crore)"]}
    assert set(inputs) <= set(Financials.model_fields)
    fin = make_fin(**inputs)

    candidates, expected_used = [], set()
    for t, country, bank, _, ev_ebitda, ev_revenue, growth, margin, beta, de, used, *_ in sections["Peers"]:
        candidates.append(
            make_candidate(
                t, country, is_bank_or_insurer=bank == "Yes", ev_ebitda=ev_ebitda, ev_revenue=ev_revenue,
                growth=growth, ebitda_margin=margin, beta=beta, debt_to_equity=de,
            )
        )
        if used == "Yes":
            expected_used.add(t)

    peers = filter_peers(fin, candidates, assumptions)
    assert {p.ticker for p in peers.selected} == expected_used

    valuation = value_company(fin, peers, assumptions, inr)
    results = sections["Results"]
    assert len(results) == 13
    for label, expected, path, *_ in results:
        actual = lookup(valuation, path)
        if expected == "skipped":
            assert actual is None, label
        else:
            assert actual == pytest.approx(expected, rel=1e-9), label

from deallens.engine.peer_filter import filter_peers


def tickers(peer_set):
    return [p.ticker for p in peer_set.selected]


def test_bad_peers_are_excluded_with_a_reason(make_fin, make_candidate, assumptions):
    candidates = [make_candidate(f"OK{i}") for i in range(6)] + [
        make_candidate("BROKEN", fetch_error="not found"),
        make_candidate("BANK", is_bank_or_insurer=True),
        make_candidate("LOW", ev_ebitda=1.9),
        make_candidate("HIGH", ev_ebitda=50.1),
        make_candidate("NONE", ev_ebitda=None),
    ]
    result = filter_peers(make_fin(), candidates, assumptions)
    assert len(result.selected) == 6 and result.confidence == "High"
    assert {e.ticker for e in result.excluded} == {"BROKEN", "BANK", "LOW", "HIGH", "NONE"}


def test_range_limits_are_inclusive(make_fin, make_candidate, assumptions):
    candidates = [make_candidate("A", ev_ebitda=2), make_candidate("B", ev_ebitda=50)]
    assert set(tickers(filter_peers(make_fin(), candidates, assumptions))) == {"A", "B"}


def test_six_domestic_peers_means_no_foreign_ones(make_fin, make_candidate, assumptions):
    candidates = [make_candidate("US1", "US")] + [make_candidate(f"IN{i}") for i in range(6)]
    result = filter_peers(make_fin(), candidates, assumptions)
    assert "US1" not in tickers(result) and result.warnings == []


def test_foreign_peers_fill_the_gap_and_lower_confidence(make_fin, make_candidate, assumptions):
    candidates = [make_candidate(f"IN{i}") for i in range(4)]
    candidates += [make_candidate(f"US{i}", "US") for i in range(5)]
    result = filter_peers(make_fin(), candidates, assumptions)
    assert len(result.selected) == 6
    assert result.confidence == "Medium" and "outside IN" in result.warnings[0]


def test_keeps_the_ten_most_similar(make_fin, make_candidate, assumptions):
    # The target grows 17.6%, so high growth numbers are the least similar.
    candidates = [make_candidate(f"P{i}", growth=0.18 + i / 100) for i in reversed(range(12))]
    result = filter_peers(make_fin(), candidates, assumptions)
    assert tickers(result) == [f"P{i}" for i in range(10)]


def test_double_listing_uses_home_and_counts_once(make_fin, make_candidate, assumptions):
    adr = make_candidate("INFY", "US", company_id="infosys", home_country="IN")
    home = make_candidate("INFY.NS", "IN", company_id="infosys", home_country="IN")
    assert tickers(filter_peers(make_fin(), [adr, home], assumptions)) == ["INFY.NS"]


def test_double_listing_falls_back_when_home_is_broken(make_fin, make_candidate, assumptions):
    adr = make_candidate("INFY", "US", company_id="infosys", home_country="IN")
    home = make_candidate("INFY.NS", company_id="infosys", home_country="IN", fetch_error="timeout")
    assert tickers(filter_peers(make_fin(), [adr, home], assumptions)) == ["INFY"]


def test_few_peers_lower_confidence(make_fin, make_candidate, assumptions):
    five = filter_peers(make_fin(), [make_candidate(f"P{i}") for i in range(5)], assumptions)
    assert five.confidence == "Medium"
    three = filter_peers(make_fin(), [make_candidate(f"P{i}") for i in range(3)], assumptions)
    assert three.confidence == "Low" and "manual review" in three.warnings[0]


def test_size_gap_is_flagged_not_dropped(make_fin, make_candidate, assumptions):
    result = filter_peers(make_fin(), [make_candidate("BIG", revenue_vs_target=40)], assumptions)
    assert result.selected[0].flags == ["Revenue is 40x the target's"]

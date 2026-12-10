"""The price file: 12 rows, 2 varieties, 6 weeks, labelled as made up."""

import json

import pytest

from market_mcp.data import load_prices


def test_the_file_has_12_prices_for_2_varieties_over_6_weeks():
    book = load_prices()

    assert len(book.weekly) == 12
    assert book.varieties == ["Nadu", "Samba"]
    assert book.weeks == 6
    assert book.unit == "rupees per kg"


def test_the_file_says_its_prices_are_made_up():
    assert "MADE-UP" in load_prices().note


def test_a_missing_week_is_refused():
    text = json.dumps(
        {
            "note": "made up",
            "unit": "rupees per kg",
            "weekly": [
                {"variety": "Nadu", "weeks_ago": 1, "rs_per_kg": 1},
                {"variety": "Nadu", "weeks_ago": 3, "rs_per_kg": 1},
            ],
            "guaranteed": {"Nadu": 1},
        }
    )

    with pytest.raises(ValueError, match="one price per variety and week"):
        load_prices(text)

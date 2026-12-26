import pytest

from deallens.engine.text_checks import fill, numbers_in, placeholder_problems, quote_ok, stray_numbers

SOURCE = "Profit fell -15% to $4.2 billion, and one customer makes up 45% of revenue, the company\u2019s fil\u00ading says."


@pytest.mark.parametrize(
    "quote, ok",
    [
        ("one customer makes up 45% of revenue", True),
        ("One  customer\nmakes up 45% of revenue", True),
        ("the company's filing says", True),
        ("5% of revenue, the company's filing", False),  # starts inside 45%
        ("Profit fell 15% to $4.2 billion", False),  # lost its minus sign
        ("Profit fell -15% to $4", False),  # too short, and ends inside 4.2
        ("and Profit fell -15% to $4", False),
        ("one customer", False),  # too short
        ("one customer makes up 54% of revenue", False),
        ("", False),
    ],
)
def test_quote_check(quote, ok):
    assert quote_ok(quote, SOURCE) is ok


def test_quote_ending_inside_a_number_fails():
    assert not quote_ok("the total amount payable is 12", "the total amount payable is 12.5 crore")


def test_numbers_in():
    assert numbers_in("fell 26.8% to 1,223 crore") == {"26.8", "1223"}


@pytest.mark.parametrize(
    "text",
    [
        "Fair value is {{blended.mid}}, against {{ asking_price }}.",
        "In Year 1 to Year 5, after FY2025 and FY26, and in Q3, the 10-K says so.",
        "Reported on 26 December 2026, December 26, 2026, May 2026 and 2026-12-26.",
        "3M Company and L&T 360 One are peers.",
    ],
)
def test_allowed_numbers(text):
    assert stray_numbers(text, ["3M Company", "L&T 360 One"]) == []


@pytest.mark.parametrize(
    "text",
    [
        "EBITDA of 45 crore",
        "EBITDA of forty-five crore",
        "Growth of 12%",
        "Growth of ten percent",
        "Worth ₹{{revenue}}",
        'The filing says "5 sites closed"',
        "About 2026 stores",
        "Year 12 looks fine",
        "Q3% higher",
        "FY20255",
        "It is \u0664\u0665 units",  # Arabic-Indic digits
        "About ½ of sales",
        "13M Company",  # not the peer 3M Company
        "{{revenue}}0",
    ],
)
def test_typed_numbers_are_caught(text):
    assert stray_numbers(text, ["3M Company"])


def test_placeholders():
    values = {"a": "1", "b": "{{a}}"}
    assert placeholder_problems("{{a}} {{ b }}", values) == []
    assert placeholder_problems("{{c}}", values) and placeholder_problems("{a}", values)
    # A filled-in value can't bring in another placeholder.
    assert fill("{{ b }} and {{a}}", values) == "{{a}} and 1"

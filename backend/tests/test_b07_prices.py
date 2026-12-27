import pytest

from app.modules.project_master_data.application.b07_prices import confirmed_price_vnd, report_display_vnd


@pytest.mark.parametrize(("raw", "expected"), [
    ("15500", 15500), ("15500.4", 15500), ("15500.5", 15501), ("15500.6", 15501),
    ("0.5", 1), ("123.123456789", 123), ("1.499999999999999999", 1),
    ("9007199254740993.5", 9007199254740994), ("999999999999999999.4", 999999999999999999),
])
def test_confirmed_unit_price(raw, expected):
    assert confirmed_price_vnd(raw) == expected


@pytest.mark.parametrize("raw", ["0.4", "999999999999999999.5", "1.0000000000000000001",
                                  "0", "01", "1e3", "NaN", "1,5", "1.0", None, True, 5.5])
def test_reject_noncanonical_or_outside_vnd(raw):
    with pytest.raises(ValueError):
        confirmed_price_vnd(raw)


def test_report_display_is_integer_text():
    assert report_display_vnd("15.500") == report_display_vnd("15500") == 15500
    assert report_display_vnd("999.999.999.999.999.999") == 999999999999999999


@pytest.mark.parametrize("raw", ["15.500,5", "15,500", "15500.5", "01", "0", "", "1.00", None])
def test_reject_invalid_report_display(raw):
    with pytest.raises(ValueError):
        report_display_vnd(raw)

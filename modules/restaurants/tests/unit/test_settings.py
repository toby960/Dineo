from decimal import Decimal

import pytest
from pydantic import ValidationError

from modules.restaurants.domain.settings import LocationSettingsData, TaxRate


def test_defaults_are_valid() -> None:
    s = LocationSettingsData()
    assert s.currency == "USD" and s.tax_percent("standard") == Decimal(0)


def test_unknown_category_falls_back_to_standard() -> None:
    s = LocationSettingsData(
        tax_rates=[
            TaxRate(category="standard", name="Tax", percent=Decimal("8.875")),
            TaxRate(category="alcohol", name="Alcohol", percent=Decimal("10")),
        ]
    )
    assert s.tax_percent("alcohol") == Decimal("10")
    assert s.tax_percent("food") == Decimal("8.875")


@pytest.mark.parametrize(
    "bad",
    [
        {"timezone": "Mars/Base"},
        {"currency": "usd"},
        {"tip_options_percent": [10, 200]},
        {"tax_rates": [{"category": "food", "name": "x", "percent": "5"}]},
        {"service_charge_percent": "-1"},
    ],
)
def test_invalid_settings_rejected(bad: dict) -> None:
    with pytest.raises(ValidationError):
        LocationSettingsData.model_validate(bad)

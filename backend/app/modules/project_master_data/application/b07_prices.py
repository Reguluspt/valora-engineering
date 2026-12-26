"""Unit prices for supplier references, separate from original document arithmetic."""

import re
from decimal import ROUND_HALF_UP, Decimal

from app.modules.project_master_data.nccq_proposal_schemas import MaximumVnd

_CANONICAL_PRICE = re.compile(r"(?:[1-9][0-9]{0,17}|(?:0|[1-9][0-9]{0,17})\.[0-9]{0,17}[1-9])")
_REPORT_VND = re.compile(r"(?:[1-9][0-9]{0,17}|[1-9][0-9]{0,2}(?:\.[0-9]{3}){1,5})")


def confirmed_price_vnd(value: str) -> int:
    """Convert a verified canonical V3 or integer V1 price at the KB boundary."""
    if not isinstance(value, str) or not _CANONICAL_PRICE.fullmatch(value):
        raise ValueError("b07_invalid_price")
    rounded = Decimal(value).to_integral_value(rounding=ROUND_HALF_UP)
    if not 1 <= rounded <= MaximumVnd:
        raise ValueError("b07_price_out_of_range")
    return int(rounded)


def report_display_vnd(text: str) -> int:
    """Only for an identified Vietnamese integer display column in a verified report."""
    if not isinstance(text, str) or not _REPORT_VND.fullmatch(text):
        raise ValueError("b07_report_display_required")
    return int(text.replace(".", ""))

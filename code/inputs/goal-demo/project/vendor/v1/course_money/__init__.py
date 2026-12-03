from decimal import Decimal


def format_money(cents: int) -> str:
    return f"¥{Decimal(cents) / Decimal(100):.2f}"

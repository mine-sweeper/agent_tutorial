from decimal import Decimal


def format_money(amount: Decimal, *, currency: str) -> str:
    if not isinstance(amount, Decimal):
        raise TypeError("2.0.0 requires a Decimal amount in yuan")
    if currency != "CNY":
        raise ValueError("this teaching package only supports CNY")
    return f"¥{amount:.2f}"

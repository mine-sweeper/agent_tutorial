"""向现有调用方提供以分为单位的金额展示。"""

from course_money import format_money


def display_total(cents: int) -> str:
    return format_money(cents)

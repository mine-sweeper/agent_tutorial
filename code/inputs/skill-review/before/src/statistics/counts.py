from collections import Counter


def count_by_event(rows):
    counts = Counter()
    for row in rows:
        if row["status"] not in {"confirmed", "cancelled"}:
            raise ValueError("未知报名状态")
        if row["status"] == "confirmed":
            counts[row["event"]] += 1
    return dict(sorted(counts.items()))

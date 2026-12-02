from collections import Counter


def count_by_event(rows):
    counts = Counter()
    for row in rows:
        if row["status"] == "cancelled":
            continue
        counts[row["event"]] += 1
    return dict(sorted(counts.items()))

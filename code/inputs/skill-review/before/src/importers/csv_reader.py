import csv
from pathlib import Path


def read_registrations(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        required = {"registration_id", "event", "status"}
        if not required.issubset(reader.fieldnames or []):
            raise ValueError("报名 CSV 缺少必需列")
        return list(reader)

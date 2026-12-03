"""只用标准库构建两个固定的教学 wheel，不访问网络。"""

import base64
import csv
import hashlib
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


def build(root: Path, major: int):
    version = f"{major}.0.0"
    info = f"course_money-{version}.dist-info"
    files = {
        "course_money/__init__.py": (root / f"vendor/v{major}/course_money/__init__.py").read_bytes(),
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: course-money\nVersion: {version}\n".encode(),
        f"{info}/WHEEL": b"Wheel-Version: 1.0\nGenerator: tutorial\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    rows = [[name, "sha256=" + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode(),
             str(len(data))] for name, data in files.items()]
    rows.append([f"{info}/RECORD", "", ""])
    record = io.StringIO(newline="")
    csv.writer(record, lineterminator="\n").writerows(rows)
    files[f"{info}/RECORD"] = record.getvalue().encode()
    target = root / "dist"
    target.mkdir(exist_ok=True)
    with ZipFile(target / f"course_money-{version}-py3-none-any.whl", "w", ZIP_DEFLATED) as wheel:
        for name, data in files.items():
            entry = ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            entry.compress_type = ZIP_DEFLATED
            entry.external_attr = 0o644 << 16
            wheel.writestr(entry, data)


if __name__ == "__main__":
    for major in (1, 2):
        build(Path(__file__).resolve().parent, major)

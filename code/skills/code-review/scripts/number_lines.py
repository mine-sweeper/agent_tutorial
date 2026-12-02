"""输出 UTF-8 文件及稳定行号，供审查报告引用。"""

from __future__ import annotations

import argparse
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description="按行显示待审查的文本文件")
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    try:
        text = args.path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        parser.exit(1, f"无法读取文件：{exc}\n")
    for number, line in enumerate(text.splitlines(), 1):
        print(f"{args.path}:{number}: {line}")


if __name__ == "__main__":
    main()

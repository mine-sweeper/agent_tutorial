"""将固定版 WideSearch 官方评分结果转换成 Harbor reward。"""

import argparse
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "vendor"))

import pandas as pd
from loguru import logger
from src.evaluation.data_loader import WideSearchQuery, WideSearchResponse
from src.evaluation.evaluation import evaluate_single_query
from src.utils import llm


def grade(answer: Path, output: Path, *, mode="llm") -> dict:
    output.mkdir(parents=True, exist_ok=True)
    # 重新评分不得沿用上一次的 reward。
    for name in ("reward.txt", "reward.json", "error.json", "metrics.json", "cells.csv", "judge-calls.json"):
        (output / name).unlink(missing_ok=True)
    llm.MODE = mode
    llm.CALLS.clear()
    llm.ERRORS.clear()
    logger.remove()
    logger.add(sys.stderr, level="WARNING")
    try:
        if mode == "llm":
            for key in ("WIDESEARCH_JUDGE_API_KEY", "WIDESEARCH_JUDGE_MODEL"):
                if not os.getenv(key, "").strip():
                    raise RuntimeError(f"missing {key}")
        evaluation = json.loads((HERE / "evaluation.json").read_text(encoding="utf-8"))
        query = WideSearchQuery("ws_zh_033", "", evaluation,
                                pd.read_csv(HERE / "gold.csv"), "zh")
        if not answer.is_file():
            raise RuntimeError("submitted answer is missing")
        response = WideSearchResponse("ws_zh_033", answer.read_text(encoding="utf-8"))
        result = evaluate_single_query(query, response, str(output / "cells.csv"))
        if llm.ERRORS or result.msg.startswith("evaluator error:"):
            raise RuntimeError("evaluator failed; this is not an agent score of zero")
        report = {**asdict(result), "grading_status": "ok", "grading_mode": mode,
                  "judge_model": os.getenv("WIDESEARCH_JUDGE_MODEL") if mode == "llm" else None}
        (output / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        # 诊断模式永不写正式 reward，不能与 LLM 判分结果混用。
        if mode == "llm":
            rewards = {k: report[k] for k in ("score", "precision_by_row", "recall_by_row", "f1_by_row",
                       "precision_by_item", "recall_by_item", "f1_by_item")}
            rewards["reward"] = report["f1_by_row"]
            (output / "reward.json").write_text(json.dumps(rewards), encoding="utf-8")
        return report
    except Exception as exc:
        (output / "error.json").write_text(json.dumps({"grading_status": "error",
            "error_type": type(exc).__name__, "message": str(exc)}, ensure_ascii=False, indent=2), encoding="utf-8")
        raise
    finally:
        (output / "judge-calls.json").write_text(json.dumps(llm.CALLS, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--answer", type=Path, default=Path("/logs/agent/batch/answer.md"))
    parser.add_argument("--output", type=Path, default=Path("/logs/verifier"))
    parser.add_argument("--mode", choices=("llm", "exact-diagnostic"), default="llm")
    args = parser.parse_args()
    grade(args.answer, args.output, mode=args.mode)

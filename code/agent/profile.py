"""查看逐条请求、按模型汇总用量；价格表由使用者提供，不内置供应商价格。"""

import argparse
import json
import math
from pathlib import Path

from agent.request_trace import summarize_requests


def load_events(paths):
    records = {}
    for path in paths:
        files = sorted(path.rglob("requests.jsonl")) if path.is_dir() else [path]
        for file in files:
            for line in file.read_text(encoding="utf-8").splitlines():
                if line.strip():
                    item = json.loads(line)
                    # Session 与 batch 中的副本可能同时被选中，按请求 ID 去重。
                    records.setdefault((item["request_id"], item["event"]), item)
    return list(records.values())


def estimate_cost(result, rates):
    if not rates or result.get("status") != "completed":
        return None
    prompt, output, cached = (result.get(k) for k in ("prompt_tokens", "completion_tokens", "cached_tokens"))
    if any(v is None for v in (prompt, output, cached)):
        return None
    writes = result.get("cache_write_tokens")
    if "cache_write" in rates and writes is None:
        return None
    writes = writes or 0
    if cached + writes > prompt or (writes and "cache_write" not in rates):
        return None
    required = ["input", "cached_input", "output"] + (["cache_write"] if writes else [])
    if any(type(rates.get(k)) not in (float, int) or not math.isfinite(rates[k]) or rates[k] < 0 for k in required):
        return None
    return ((prompt - cached - writes) * rates["input"] + cached * rates["cached_input"]
            + output * rates["output"] + writes * rates.get("cache_write", 0)) / 1_000_000


def report(events, prices=None):
    starts = {e["request_id"]: e for e in events if e["event"] == "llm_request"}
    ends = {e["request_id"]: e for e in events if e["event"] == "llm_result"}
    lines = ["| 请求 ID | 用途 | 模型 | 输入 | 缓存命中 | 缓存写入 | 输出 | 秒 | 状态 | 估算费用 |",
             "|---|---|---|---:|---:|---:|---:|---:|---|---:|"]
    groups = {}
    def shown(value):
        return "未知" if value is None else str(value)
    for request_id, start in starts.items():
        end = ends.get(request_id, {})
        model = end.get("model") or start["model"]
        cost = estimate_cost(end, (prices or {}).get(model))
        lines.append("| " + " | ".join(map(str, [request_id, start["purpose"], model,
            *[shown(end.get(k)) for k in ("prompt_tokens", "cached_tokens", "cache_write_tokens", "completion_tokens", "elapsed_seconds")],
            end.get("status", "pending"), "未知" if cost is None else f"{cost:.8f}"])) + " |")
        group = groups.setdefault(model, {"events": [], "cost": 0, "cost_complete": True})
        group["events"].append(start)
        if end:
            group["events"].append(end)
        group["cost"] += cost or 0
        group["cost_complete"] &= cost is not None
    for model, group in groups.items():
        totals = summarize_requests(group["events"])
        totals.update({"model": model, "known_cost": group["cost"], "cost_complete": group["cost_complete"]})
        lines.extend(["", json.dumps(totals, ensure_ascii=False)])
    lines.extend(["", "缺失字段显示未知；不完整累计只是已知下界。费用单位沿用价格表，各费率按每百万 Token 填写。",
                  "请求耗时之和不等于任务耗时，尤其存在并行子任务时。独立 VLM 与 verifier 需另行统计。"])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="requests.jsonl 或包含它们的目录")
    parser.add_argument("--prices", type=Path, help="按实际返回模型名配置 input/cached_input/output，可选 cache_write")
    args = parser.parse_args()
    events = load_events(args.paths)
    if not events:
        parser.error("没有请求记录。")
    prices = json.loads(args.prices.read_text()) if args.prices else None
    print(report(events, prices))


if __name__ == "__main__":
    main()

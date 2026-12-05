"""直接比较普通 Agent 的两次 batch 输出，不负责判断答案是否正确。"""

import argparse
import json
from pathlib import Path


def reading_audit(batch):
    if not (batch / "config.json").is_file() or not (batch / "trajectory.jsonl").is_file():
        return "未知"
    config = json.loads((batch / "config.json").read_text())
    expected = set(config.get("attachments", []))
    read = set()
    for line in (batch / "trajectory.jsonl").read_text().splitlines():
        item = json.loads(line)
        if item.get("event") == "tool" and item.get("name") == "read_file":
            result = json.loads(item["result"])
            if isinstance(result.get("content"), str) and result.get("path") in expected:
                read.add(result["path"])
    if config.get("reading_mode") == "full":
        return "全文已读取" if expected and expected <= read else "全文未读齐"
    if config.get("reading_mode") == "retrieval":
        return "偏离：读取了全文" if read else "需核对命令读取范围"
    return "未设置"


def compare(paths):
    lines = ["| 运行 | 路径 | 读取策略检查 | 请求数 | 工具数 | 已知输入 | 已知输出 | 已知缓存命中 | 用量完整 | 缓存量完整 | 总耗时（秒） | 状态 |",
             "|---|---|---|---:|---:|---:|---:|---:|---|---|---:|---|"]
    for path in paths:
        metrics = json.loads((path / "metrics.json").read_text())
        config = json.loads((path / "config.json").read_text())
        route = metrics.get("routing", {})
        if not config.get("router_model"):
            route_label = "不使用路由"
        elif route.get("route") == "direct":
            route_label = "路由→直接回答"
            if config.get("router_thinking") == "off":
                route_label += "（分类关闭思考）"
        elif route.get("route") == "agent":
            route_label = f"路由→Agent（{route.get('reason', '未知原因')}）"
        else:
            route_label = "路由结果未知"
        def show(key):
            value = metrics.get(key)
            if key == "cached_tokens" and not metrics.get("cache_usage_complete"):
                return f"≥{value}（不完整）" if value else "未知"
            return "未知" if value is None else str(value)
        lines.append("| " + " | ".join([path.name, route_label, reading_audit(path), *[show(k) for k in (
            "model_requests", "tool_calls", "prompt_tokens", "completion_tokens", "cached_tokens",
            "usage_complete", "cache_usage_complete", "elapsed_seconds", "status")]]) + " |")
    lines.extend(["", "统计不完整时，累计值只是已知下界。completed 只表示运行结束，答案仍需核对。",
        "检索组调用 read_file 全文读取时标为偏离；exec 的具体读取范围还需看轨迹，不能只按配置名称解释差异。"])
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", type=Path, help="agent.batch 的输出目录")
    print(compare(parser.parse_args().paths))

"""汇总 Harbor trial，保留错误与缺失用量，不把它们当零成本成功。"""

import argparse
import json
from pathlib import Path


def summarize(job: Path) -> list[dict]:
    rows = []
    for path in sorted(job.glob("*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        error = result.get("exception_info") or {}
        rewards = (result.get("verifier_result") or {}).get("rewards") or {}
        agent = result.get("agent_result") or {}
        detail = (agent.get("metadata") or {}).get("tutorial") or {}
        rows.append({"trial": path.parent.name, "agent": result["agent_info"],
                     "task_checksum": result["task_checksum"],
                     "error": error.get("exception_type"),
                     "reward_valid": result.get("reward_valid", False),
                     "rewards": rewards, "input_tokens": agent.get("n_input_tokens"),
                     "output_tokens": agent.get("n_output_tokens"),
                     "agent_metrics": detail})
    if not rows:
        raise ValueError("没有找到 trial 的 result.json。")
    return rows


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("job", type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.job), ensure_ascii=False, indent=2))

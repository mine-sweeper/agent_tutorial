"""从环境中的模型名生成可直接交给 Harbor CLI 的本地配置；不写入密钥。"""

import argparse
import json
import os
from pathlib import Path


def configure(source: Path, output: Path, model: str, context_window: int | None = None) -> None:
    if not model.strip():
        raise ValueError("请先配置 OPENAI_MODEL，或传入 --model。")
    config = json.loads(source.read_text(encoding="utf-8"))
    for agent in config["agents"]:
        agent["model_name"] = model
        agent["skip_model_parsing"] = True
        if context_window is not None:
            kwargs = agent.setdefault("kwargs", {})
            if context_window <= kwargs.get("output_reserve", 4096) + 1024:
                raise ValueError("上下文预算必须大于输出预留与安全余量之和。")
            kwargs["context_window"] = context_window
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path("evals/harbor/configs/widesearch.json"))
    parser.add_argument("--output", type=Path, default=Path("evals/harbor/configs/local.json"))
    parser.add_argument("--model", default=os.getenv("OPENAI_MODEL", ""))
    parser.add_argument("--context-window", type=int,
                        help="本地上下文估算预算；按实际模型容量配置，未提供时沿用模板或 Agent 默认值")
    args = parser.parse_args()
    configure(args.source, args.output, args.model, args.context_window)
    print(args.output)

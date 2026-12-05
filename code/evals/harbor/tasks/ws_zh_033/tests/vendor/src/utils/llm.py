"""教程适配层：官方评分 prompt 使用 OpenAI-compatible API；严格记录裁判失败。

评分公式和 prompt 位于上游 evaluation/ 文件；本文件替换原服务商连接层。
"""

import ast
import json
import os
from time import perf_counter
from types import SimpleNamespace

MODE = "llm"
CALLS = []
ERRORS = []


def llm_completion(messages, model_config_name="default_eval_config"):
    from src.evaluation.metric_utils import parse_markdown_json

    mapping = messages.startswith("Your task is to align two vocabularies")
    if mapping:
        origins = ast.literal_eval(messages.split("The vocabulary to be aligned is as follows:\n", 1)[1].split("\n\n", 1)[0])
        references = ast.literal_eval(messages.split("The reference vocabulary is as follows:\n", 1)[1].split("\n\n", 1)[0])
    else:
        pairs = ast.literal_eval(messages.split("====== response-start ======\n", 1)[1].split("\n====== response-end", 1)[0])
    started = perf_counter()
    record = {"kind": "mapping" if mapping else "column", "mode": MODE}
    try:
        if MODE == "exact-diagnostic":
            if mapping:
                parsed = {s: s for s in origins if s in references}
            else:
                parsed = {key: int(value["response"] == value["target"]) for key, value in pairs.items()}
            content = "```json\n" + json.dumps(parsed, ensure_ascii=False) + "\n```"
        else:
            from openai import OpenAI
            client = OpenAI(api_key=os.environ["WIDESEARCH_JUDGE_API_KEY"],
                            base_url=os.getenv("WIDESEARCH_JUDGE_BASE_URL") or None,
                            max_retries=0, timeout=90)
            completion = client.chat.completions.create(
                model=os.environ["WIDESEARCH_JUDGE_MODEL"],
                messages=[{"role": "user", "content": messages}],
                temperature=0, max_tokens=4096)
            if completion.choices[0].finish_reason != "stop":
                raise ValueError("judge did not finish normally")
            content = completion.choices[0].message.content or ""
            parsed = parse_markdown_json(content)
            record["usage"] = completion.usage.model_dump() if completion.usage else None
        if not isinstance(parsed, dict):
            raise ValueError("judge returned invalid JSON")
        if mapping:
            if any(k not in origins or v not in references for k, v in parsed.items()):
                raise ValueError("judge mapping is outside supplied vocabularies")
        elif (set(parsed) != set(pairs) or any(type(v) is not int or v not in (0, 1) for v in parsed.values())):
            raise ValueError("judge must return one binary score for every pair")
        record["result"] = parsed
        return SimpleNamespace(content=content)
    except Exception as exc:
        ERRORS.append(type(exc).__name__)
        record["error_type"] = type(exc).__name__
        raise RuntimeError("WideSearch judge failed; see judge-calls.json") from None
    finally:
        record["elapsed_seconds"] = round(perf_counter() - started, 3)
        CALLS.append(record)

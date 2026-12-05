"""从当前用户选定的 Session 轨迹生成候选 Skill，不自动安装或修改 Memory。"""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil

import yaml

from agent.llm import create_chat_completion
from agent.request_trace import request_purpose
from agent.skills import NAME_PATTERN
from agent.trajectory import redact

PROMPT = Path(__file__).with_name("prompts") / "learn_skill.md"
MAX_SOURCE_BYTES = 1_000_000
MAX_INPUT_CHARS = 100_000
# 部分服务把推理输出也计入 max_tokens；为完整的 JSON 和 Skill 正文留出空间。
MAX_GENERATION_TOKENS = 16_000
GENERATION_TIMEOUT_SECONDS = 180
EVENTS = {"user", "tool", "assistant", "turn_end"}


def load_trajectory(path, session_id):
    if path.is_symlink() or not path.is_file():
        raise ValueError("找不到普通 trajectory 文件；请先用 --record-trajectory 完成任务。")
    with path.open("rb") as stream:
        data = stream.read(MAX_SOURCE_BYTES + 1)
    if len(data) > MAX_SOURCE_BYTES:
        raise ValueError("trajectory 超过 1 MB；请用较短的专用会话记录要总结的任务。")
    events, seen = [], set()
    try:
        for line in data.decode("utf-8").splitlines():
            item = json.loads(line)
            if (not isinstance(item, dict) or item.get("version") != 1
                    or item.get("session_id") != session_id or item.get("event") not in EVENTS
                    or not isinstance(item.get("id"), str) or not item["id"] or item["id"] in seen):
                raise ValueError("trajectory 事件版本、归属或 ID 无效。")
            seen.add(item["id"])
            events.append(redact(item))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("trajectory 不是完整的 UTF-8 JSONL。") from exc
    if not any(e["event"] == "user" for e in events) or not any(e["event"] == "tool" for e in events):
        raise ValueError("trajectory 需要同时包含用户消息与实际工具结果。")
    source = json.dumps(events, ensure_ascii=False)
    if len(source) > MAX_INPUT_CHARS:
        raise ValueError("整理后的 trajectory 过长；不截断证据，请改用较短的任务会话。")
    return events, hashlib.sha256(data).hexdigest()


def parse_candidate(completion, events):
    if not completion.choices:
        raise ValueError("模型没有返回候选 Skill。")
    choice = completion.choices[0]
    if choice.finish_reason != "stop" or choice.message.tool_calls:
        raise ValueError("候选 Skill 输出未完整结束，或包含不允许的工具调用。")
    text = (choice.message.content or "").strip()
    fenced = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n```", text, re.DOTALL)
    if fenced:
        text = fenced[1]
    try:
        value = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError("候选 Skill 必须是有效 JSON。") from exc
    if not isinstance(value, dict) or set(value) != {"description", "lessons", "body"}:
        raise ValueError("候选 Skill 需要 description、lessons、body。")
    for field, limit in (("description", 1024), ("body", 24_000)):
        if not isinstance(value[field], str) or not 1 <= len(value[field].strip()) <= limit:
            raise ValueError(f"候选 Skill 的 {field} 为空或过长。")
    if not isinstance(value["lessons"], list) or not 1 <= len(value["lessons"]) <= 12:
        raise ValueError("需要 1—12 条带来源的候选经验。")
    known = {event["id"] for event in events}
    for lesson in value["lessons"]:
        if not isinstance(lesson, dict) or set(lesson) != {"lesson", "scope", "evidence"}:
            raise ValueError("每条经验需要 lesson、scope、evidence。")
        if any(not isinstance(lesson[k], str) or not lesson[k].strip() for k in ("lesson", "scope")):
            raise ValueError("经验与适用范围不能为空。")
        refs = lesson["evidence"]
        if (not isinstance(refs, list) or not refs
                or any(not isinstance(ref, str) or ref not in known for ref in refs)):
            raise ValueError("经验引用了不存在的轨迹事件。")
    return value


def generate_skill(session, name, revision=1):
    if not isinstance(name, str) or len(name) > 64 or not NAME_PATTERN.fullmatch(name):
        raise ValueError("Skill 名称使用小写字母、数字和单个连字符，最长 64 字符。")
    if type(revision) is not int or not 1 <= revision <= 999:
        raise ValueError("revision 须为 1—999。")
    # 先验证输出范围和已存在版本，失败时不调用模型。
    directory = session.scope.resolve(f"artifacts/learned-skills/{name}/v{revision}", write=True)
    if directory.exists():
        raise ValueError("该候选版本已存在；请使用新的 --revision，不覆盖旧版本。")
    events, source_hash = load_trajectory(session.control / "trajectory.jsonl", session.id)
    messages = [{"role": "system", "content": PROMPT.read_text(encoding="utf-8")},
                {"role": "user", "content": json.dumps({"skill_name": name, "events": events}, ensure_ascii=False)}]
    with request_purpose("skill_learning"):
        completion = create_chat_completion(
            messages, max_tokens=MAX_GENERATION_TOKENS, timeout=GENERATION_TIMEOUT_SECONDS)
    candidate = parse_candidate(completion, events)
    generated_at = datetime.now(timezone.utc).isoformat()
    metadata = {"name": name, "description": candidate["description"].strip(),
                "status": "candidate", "revision": revision, "generated_at": generated_at}
    skill = "---\n" + yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False) + "---\n\n" + candidate["body"].strip() + "\n"
    reflection = "# 候选经验与来源\n\n" + "\n\n".join(
        f"## {i}. {lesson['lesson']}\n\n适用范围：{lesson['scope']}\n\n来源事件：{', '.join(lesson['evidence'])}"
        for i, lesson in enumerate(candidate["lessons"], 1)) + "\n"
    manifest = {"status": "candidate", "revision": revision, "generated_at": generated_at,
                "session_id": session.id, "source": ".session-state/{session_id}/trajectory.jsonl".format(session_id=session.id),
                "source_sha256": source_hash, "event_count": len(events),
                "model": os.getenv("OPENAI_MODEL"), "completion_id": completion.id,
                "note": "来源 ID 存在只表示可追溯，不证明经验正确；尚未在新任务中验证。"}
    directory.mkdir(parents=True)
    try:
        (directory / "SKILL.md").write_text(skill, encoding="utf-8")
        (directory / "reflection.md").write_text(reflection, encoding="utf-8")
        (directory / "source.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except BaseException:
        shutil.rmtree(directory)
        raise
    return directory

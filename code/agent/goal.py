"""Plan → 用户确认 → Exec ↔ Verify；状态由 Harness 保存和调度。"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import tempfile
from dataclasses import asdict
from pathlib import Path

from agent.agent import Message, chat_once
from agent.request_trace import request_purpose
from agent.context import ContextManager, ContextPolicy
from agent.tools.exec import CommandPolicy, bind_command_policy
from agent.tools.policy import bind_tools

logger = logging.getLogger(__name__)
PROMPTS = Path(__file__).with_name("prompts")
HEADINGS = ("目标", "范围与约束", "执行计划", "验收标准")
CRITERION = re.compile(r"^- \[ \] (A[1-9][0-9]*) \[(用户|Plan)\] (.+)$")
DEFAULT_LIMITS = {"stages": 12, "requests": 80, "tools": 120}
MAX_PLAN_BYTES = 32_000
MAX_EVIDENCE_BYTES = 24_000


class GoalBudgetError(RuntimeError):
    pass


def parse_stage_report(phase: str, text: str) -> dict:
    """按阶段协议解析；Markdown 不要求第一个字符就是标题。"""
    value = text.lstrip("\ufeff \t\r\n").rstrip()
    if not value:
        raise ValueError(f"{phase} 阶段返回空内容，不能继续流转。")
    # 只移除包住整份响应的围栏，不搜索、截取或修补 JSON 内部片段。
    fenced = re.fullmatch(
        r"(?P<fence>`{3,}|~{3,})(?:markdown|md|json)?[ \t]*\r?\n"
        r"(?P<body>[\s\S]*?)\r?\n(?P=fence)", value, flags=re.IGNORECASE,
    )
    if fenced:
        value = fenced["body"].strip()
    if phase == "plan" and (re.search(r"(?m)^##[ \t]+目标[ \t]*\r?$", value)
                            or not value.startswith(("{", "["))):
        return {"status": "ready", "summary": "请审阅任务计划与验收标准。", "plan_markdown": value}
    try:
        report = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{phase} 阶段的 JSON 格式不合法：{exc.msg}（第 {exc.lineno} 行，第 {exc.colno} 列）。") from exc
    if not isinstance(report, dict):
        raise ValueError(f"{phase} 阶段结果必须是 JSON 对象。")
    return report


def parse_plan(markdown: str) -> dict:
    """Markdown 是计划本体；只对必要标题和验收条目做最小格式校验。"""
    if not isinstance(markdown, str) or len(markdown.encode()) > MAX_PLAN_BYTES:
        raise ValueError("计划必须是不超过 32000 字节的 Markdown。")
    sections: dict[str, list[str]] = {}
    current = None
    for line in markdown.splitlines():
        if line.startswith("## "):
            current = line[3:].strip()
            if current not in HEADINGS or current in sections:
                raise ValueError("计划须按顺序包含且仅包含：目标、范围与约束、执行计划、验收标准。")
            sections[current] = []
        elif current:
            sections[current].append(line)
    if tuple(sections) != HEADINGS or any(not "\n".join(v).strip() for v in sections.values()):
        raise ValueError("计划的四个必要部分必须按顺序出现且非空。")
    criteria = {}
    for line in sections["验收标准"]:
        if not line.strip():
            continue
        match = CRITERION.fullmatch(line)
        if not match or "检查：" not in match[3] or not match[3].split("检查：", 1)[1].strip():
            raise ValueError("验收条目格式：- [ ] A1 [用户或Plan] 标准；检查：具体方法（每项一行）。")
        if match[1] in criteria:
            raise ValueError("验收标准 ID 不能重复。")
        criteria[match[1]] = line
    if not criteria:
        raise ValueError("至少需要一项可检查的验收标准。")
    return {"criteria": criteria, "protected": {
        key: "\n".join(sections[key]).strip() for key in ("目标", "范围与约束", "验收标准")}}


def _atomic_text(path: Path, content: str) -> None:
    if path.is_symlink():
        raise ValueError("Goal 控制文件不能是符号链接。")
    descriptor, name = tempfile.mkstemp(prefix="goal-", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 必须是非空字符串。")
    return value


def evidence_problem(result, tool: str | None = None) -> str | None:
    """由实际工具返回计算是否可用，不能信任模型或元数据自报成功。"""
    if not isinstance(result, dict):
        return "工具结果不是对象"
    if "error" in result:
        return "工具返回错误"
    if tool == "exec" or "exit_code" in result:
        if result.get("timed_out"):
            return "命令超时"
        if result.get("exit_code") != 0:
            return f"命令 exit_code={result.get('exit_code')}"
        if result.get("stdout_truncated") or result.get("stderr_truncated"):
            return "命令输出被截断"
    return None


class GoalRunner:
    def __init__(self, session, instructions: str, *, context: ContextManager | None = None,
                 trace_tools: bool = False, limits: dict | None = None):
        self.session = session
        self.instructions = instructions
        self.policy = context.policy if context else ContextPolicy(
            mode="full", window=96_000, output_reserve=4096)
        self.trace_context = context.trace if context else False
        self.trace_tools = trace_tools
        self.directory = session.control / "goal"
        if self.directory.is_symlink():
            raise ValueError("Goal 控制目录不能是符号链接。")
        self.directory.mkdir(exist_ok=True)
        self.limits = limits or {}
        if set(self.limits) - set(DEFAULT_LIMITS) or any(
                type(v) is not int or v <= 0 for v in self.limits.values()):
            raise ValueError("Goal 预算必须是正整数。")
        if self.state is not None:
            if self.state.get("version") != 1:
                raise ValueError("不支持的 Goal 状态版本。")
            self.state["limits"].update(self.limits)
            self.session.save()

    @property
    def state(self):
        return self.session.state.get("goal")

    def start(self, task: str):
        if self.state is not None:
            raise ValueError("该 Session 已有 Goal，请使用新会话创建其他目标。")
        task = _text(task, "目标")
        if len(task.encode()) > 16_000:
            raise ValueError("目标文本不能超过 16000 字节。")
        self.session.state["goal"] = {
            "version": 1, "task": task, "feedback": [], "phase": "plan", "status": "running",
            "reason": "", "revision": 0, "plan_file": None, "plan_sha256": None,
            "approved_sha256": None, "approved_contract": None, "approvals": [],
            "last_exec": None, "last_verify": None, "last_record": None,
            "exec_records": [],
            "limits": {**DEFAULT_LIMITS, **self.limits},
            "used": {"stages": 0, "requests": 0, "tools": 0},
            "usage": {"prompt_tokens": 0, "completion_tokens": 0, "usage_complete": True},
        }
        self.session.save()

    def plan(self) -> str:
        name = self.state["plan_file"]
        if not isinstance(name, str) or not re.fullmatch(r"plan-[0-9]{4,}\.md", name):
            raise ValueError("Goal 没有有效的计划文件。")
        path = self.directory / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_PLAN_BYTES:
            raise ValueError("计划文件丢失、越界或超限。")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != self.state["plan_sha256"]:
            raise ValueError("计划文件在保存后被修改，请通过计划反馈生成新版本再确认。")
        return data.decode("utf-8")

    def approve(self):
        if self.state["status"] != "awaiting_confirmation":
            raise ValueError("当前没有等待确认的计划。")
        contract = parse_plan(self.plan())["protected"]
        self.state.update(approved_sha256=self.state["plan_sha256"], approved_contract=contract,
                          phase="exec", status="running", reason="")
        self.state["approvals"].append({"revision": self.state["revision"],
                                        "sha256": self.state["plan_sha256"], "source": "user"})
        self.session.save()

    def revise(self, feedback: str):
        feedback = _text(feedback, "反馈")
        if len(feedback.encode()) > 8000 or len(self.state["feedback"]) >= 20:
            raise ValueError("反馈过长或超过 20 次，请新建目标。")
        if self.state["plan_file"]:
            try:
                self.plan()
            except ValueError:
                # 用户明确要求重规划时，从原始目标与反馈重新生成；不采用被改写的正文。
                self.state.update(plan_file=None, plan_sha256=None)
        self.state["feedback"].append(feedback)
        self.state.update(phase="plan", status="running", reason="", approved_sha256=None,
                          approved_contract=None, last_verify=None)
        self.session.save()

    def _consume(self, kind: str):
        if self.state["used"][kind] >= self.state["limits"][kind]:
            raise GoalBudgetError(f"Goal 的 {kind} 预算已耗尽；进度保留，未宣布完成。")
        self.state["used"][kind] += 1
        self.session.save()

    def _payload(self, phase: str):
        return {
            "phase": phase, "original_task": self.state["task"], "user_feedback": self.state["feedback"],
            "plan_file": self.state["plan_file"], "plan_markdown": self.plan() if self.state["plan_file"] else None,
            "attachments": self.session.state["attachments"],
            "last_exec": self.state["last_exec"], "last_verify": self.state["last_verify"],
            "exec_evidence": self._exec_evidence() if phase == "verify" else None,
            "stage_note": self.state["reason"],
        }

    def _exec_evidence(self):
        """将程序实际记录的 Exec 命令交给 Verify，不能用执行者的摘要替代历史证据。"""
        entries = []
        omitted = 0
        for name in reversed(self.state.get("exec_records", [])):
            if not re.fullmatch(r"stage-[0-9]{4,}-exec\.json", name):
                raise ValueError("执行记录路径不合法。")
            path = self.directory / name
            if path.is_symlink():
                raise ValueError("执行记录不能是符号链接。")
            record = json.loads(path.read_text(encoding="utf-8"))
            for event in record["events"]:
                if event["event"] != "tool" or event["name"] != "exec":
                    continue
                entry = {"stage": name, "exec_call_id": event["call_id"],
                         "arguments": event["arguments"], "result": event["result"]}
                if len(json.dumps([*entries, entry], ensure_ascii=False).encode()) > MAX_EVIDENCE_BYTES:
                    omitted += 1
                else:
                    entries.append(entry)
        return {"entries": entries, "complete": omitted == 0, "omitted_commands": omitted}

    def advance(self):
        """只推进一个阶段；阶段响应不是面向用户的最终交付。"""
        if self.state is None:
            raise ValueError("请先创建 Goal。")
        if self.state["status"] in {"done", "awaiting_confirmation"}:
            return
        phase = self.state["phase"]
        if phase not in {"plan", "exec", "verify"}:
            raise ValueError("未知的 Goal 阶段。")
        record = {"phase": phase, "events": [], "status": "running"}
        path = None
        evidence_count = 0

        def tag_evidence(call_id, result):
            nonlocal evidence_count
            evidence_count += 1
            value = json.loads(result)
            value["goal_evidence_id"] = f"V{evidence_count}"
            problem = evidence_problem(value)
            value["goal_evidence_usable"] = problem is None
            value["goal_evidence_error"] = problem
            return json.dumps(value, ensure_ascii=False)

        def persist():
            if path is not None:
                _atomic_text(path, json.dumps(record, ensure_ascii=False, indent=2))

        def event(item):
            if item["event"] == "request":
                self._consume("requests")  # 请求发出前扣除；失败请求也占预算。
                self.state["usage"]["usage_complete"] = False
            elif item["event"] == "before_tool":
                self._consume("tools")
            elif item["event"] == "completion":
                for key in ("prompt_tokens", "completion_tokens"):
                    value = item.get(key)
                    if value is not None:
                        self.state["usage"][key] += value
            record["events"].append(item)
            persist()
            self.session.save()

        try:
            payload = self._payload(phase)
            if phase != "plan" and self.state["approved_sha256"] != self.state["plan_sha256"]:
                raise ValueError("当前计划尚未批准，不能执行或验收。")
            self._consume("stages")
            path = self.directory / f"stage-{self.state['used']['stages']:04d}-{phase}.json"
            self.state["last_record"] = path.name
            if phase == "exec":
                self.state.setdefault("exec_records", []).append(path.name)
            self.state.update(status="running", reason="")
            self.session.save()
            persist()
            tools = {"plan": ["read_file"], "exec": ["read_file", "write_file", "exec"],
                     "verify": ["read_file", "exec"]}[phase]
            prompt = (PROMPTS / f"goal_{phase}.md").read_text(encoding="utf-8")
            instructions = self.instructions + "\n\n" + prompt
            record["plan_sha256"] = self.state["plan_sha256"]
            messages = [Message("user", json.dumps(payload, ensure_ascii=False))]
            with bind_tools(tools), bind_command_policy(CommandPolicy(
                    read_only=phase == "verify", protect_inputs=True)), request_purpose(f"goal_{phase}"):
                for attempt in range(2 if phase == "verify" else 1):
                    reply = chat_once(
                        messages, instructions=instructions, trace_tools=self.trace_tools,
                        attachments=self.session.state["attachments"],
                        context=ContextManager(self.policy, trace=self.trace_context), on_event=event,
                        tool_result_transform=tag_evidence if phase == "verify" else None)
                    record["reply"] = asdict(reply)
                    persist()
                    if reply.finish_reason != "stop" or len(reply.text.encode()) > 64_000:
                        raise ValueError("阶段响应未正常结束或超过大小上限。")
                    try:
                        report = parse_stage_report(phase, reply.text)
                        self._accept(phase, report, record)
                    except ValueError as exc:
                        if phase != "verify":
                            raise
                        record.setdefault("validation_errors", []).append(str(exc))
                        if attempt == 1:
                            raise
                        # 反馈实际错误与已记录证据，最多纠正一次；不能自动改成通过。
                        record["rejected_reply"] = asdict(reply)
                        record["correction_attempts"] = 1
                        # 保持一个完整的当前任务，避免 recent/summary 策略裁掉批准计划。
                        messages = [Message("user", json.dumps({**payload,
                            "previous_verify_report": reply.text,
                            "verification_feedback": self._verification_feedback(str(exc), record),
                        }, ensure_ascii=False))]
                        persist()
                        continue
                    break
            record.update(status="accepted", report=report, next_phase=self.state["phase"])
            # 请求与响应数量、所有 usage 完整时，才能将用量标记为完整。
            record["usage_complete"] = self._complete_usage(record)
            self._refresh_usage_complete(record)
        except Exception as exc:
            status = "budget_exhausted" if isinstance(exc, GoalBudgetError) else "blocked"
            self.state.update(status=status, reason=f"{type(exc).__name__}: {exc}")
            record.update(status=status, error=self.state["reason"])
        finally:
            persist()
            self.session.save()
        logger.info("goal_stage phase=%s status=%s next=%s", phase, self.state["status"], self.state["phase"])

    @staticmethod
    def _verification_feedback(error, record):
        evidence = []
        expanded_bytes = 0
        for event in record["events"]:
            if event["event"] != "tool":
                continue
            value = json.loads(event["result"])
            problem = evidence_problem(value, event["name"])
            item = {"id": value.get("goal_evidence_id", event["call_id"]),
                    "tool": event["name"], "usable": problem is None, "error": problem}
            detail = {"arguments": event["arguments"], "result": value}
            size = len(json.dumps(detail, ensure_ascii=False).encode())
            if expanded_bytes + size <= MAX_EVIDENCE_BYTES:
                item.update(detail)
                expanded_bytes += size
            else:
                item["details_omitted"] = True
            evidence.append(item)
        return {"validation_error": error, "current_verify_evidence": evidence,
                "instruction": "上份验收报告未通过程序校验。根据实际证据纠正一次；需要时用只读工具补查。"
                "不可用、缺失或截断的证据不能支持通过。一个命令中部分检查成功但最终失败，也须单独重查。"
                "不能只删掉报错引用后凭空宣称通过；无法补证时返回 retry、replan 或 blocked。"
                "保持批准计划和验收标准不变，只返回本阶段规定的 JSON。"}

    @staticmethod
    def _complete_usage(record):
        requests = [e for e in record["events"] if e["event"] == "request"]
        replies = [e for e in record["events"] if e["event"] == "completion"]
        return len(requests) == len(replies) and all(
            e.get("prompt_tokens") is not None and e.get("completion_tokens") is not None for e in replies)

    def _refresh_usage_complete(self, current):
        previous = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(self.directory.glob("stage-*.json"))
                    if p.name != self.state["last_record"]]
        self.state["usage"]["usage_complete"] = all(self._complete_usage(r) for r in [*previous, current])

    def _accept(self, phase, report, record):
        required = {"status", "summary", "plan_markdown" if phase == "plan" else (
            "artifacts" if phase == "exec" else "checks")}
        if set(report) != required:
            raise ValueError(f"{phase} 结果字段须为 {sorted(required)}。")
        _text(report["summary"], "summary")
        status = report["status"]
        allowed = {"plan": {"ready", "blocked"}, "exec": {"ready_for_verify", "replan", "blocked"},
                   "verify": {"pass", "retry", "replan", "blocked"}}[phase]
        if not isinstance(status, str) or status not in allowed:
            raise ValueError(f"{phase} 返回了未知状态。")
        if status == "blocked":
            self.state.update(status="blocked", reason=report["summary"])
            return
        if phase == "plan":
            parsed = parse_plan(report["plan_markdown"])
            revision = self.state["revision"] + 1
            filename = f"plan-{revision:04d}.md"
            markdown = report["plan_markdown"].strip() + "\n"
            digest = hashlib.sha256(markdown.encode()).hexdigest()
            _atomic_text(self.directory / filename, markdown)
            inherited = self.state["approved_contract"] == parsed["protected"]
            self.state.update(revision=revision, plan_file=filename, plan_sha256=digest,
                              status="running" if inherited else "awaiting_confirmation",
                              phase="exec" if inherited else "plan", reason=report["summary"])
            if inherited:
                self.state["approved_sha256"] = digest
                self.state["approvals"].append({"revision": revision, "sha256": digest, "source": "inherited"})
        elif phase == "exec":
            artifacts = report["artifacts"]
            if not isinstance(artifacts, list) or not all(isinstance(p, str) for p in artifacts):
                raise ValueError("artifacts 必须是文件路径数组。")
            for name in artifacts:
                if not self.session.scope.resolve(name, write=True).is_file():
                    raise ValueError(f"交付文件不存在：{name}")
            self.state.update(last_exec=report, phase="verify" if status == "ready_for_verify" else "plan",
                              status="running", reason="")
        else:
            self._check_verification(report, record)
            self.state.update(last_verify=report, status="done" if status == "pass" else "running",
                              phase={"pass": "done", "retry": "exec", "replan": "plan"}[status], reason="")

    def _check_verification(self, report, record):
        checks = report["checks"]
        criteria = parse_plan(self.plan())["criteria"]
        if not isinstance(checks, list) or len(checks) != len(criteria):
            raise ValueError("Verify 必须逐项覆盖全部验收标准。")
        evidence = {}
        for item in record["events"]:
            if item["event"] != "tool":
                continue
            result = json.loads(item["result"])
            problem = evidence_problem(result, item["name"])
            evidence[item["call_id"]] = problem
            # 同时保留 API 调用 ID 供追查；模型优先引用结果正文中明确可见的 V 编号。
            if isinstance(result, dict) and isinstance(result.get("goal_evidence_id"), str):
                evidence[result["goal_evidence_id"]] = problem
        seen = set()
        invalid = []
        for check in checks:
            if (not isinstance(check, dict) or set(check) != {"id", "passed", "evidence"}
                    or not isinstance(check["id"], str) or check["id"] not in criteria or check["id"] in seen
                    or type(check["passed"]) is not bool or not isinstance(check["evidence"], list)
                    or not all(isinstance(e, str) for e in check["evidence"])):
                raise ValueError("Verify 条目必须包含唯一 id、布尔 passed 和证据调用 ID 数组。")
            seen.add(check["id"])
            if check["passed"]:
                if not check["evidence"]:
                    invalid.append(f"{check['id']} 缺少证据")
                for ref in check["evidence"]:
                    if ref not in evidence:
                        invalid.append(f"{check['id']} 引用未知证据 {ref}")
                    elif evidence[ref] is not None:
                        invalid.append(f"{check['id']} 引用不可用证据 {ref}（{evidence[ref]}）")
        if invalid:
            raise ValueError("验收证据校验失败：" + "；".join(invalid))
        if report["status"] == "pass" and not all(c["passed"] for c in checks):
            raise ValueError("仍有未通过的验收标准，不能完成 Goal。")

"""宿主机上的 Harbor 适配器；模型与工具循环在任务容器中执行。"""

import json
import shlex
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import Field
from harbor.agents.agent_auth_resolution import ModelConnectionSpec, ProviderAccess
from harbor.agents.capabilities import AgentCapabilities
from harbor.agents.installed.base import BaseInstalledAgent, with_prompt_template
from harbor.agents.options import InstalledAgentOptions
from harbor.models.agent.context import AgentContext
from harbor.models.model_api_format import ModelApiFormat


class TutorialOptions(InstalledAgentOptions):
    max_tool_rounds: int = Field(default=40, ge=1, le=100)
    enable_subagents: bool = False
    context_window: int = Field(default=96_000, ge=8192)
    output_reserve: int = Field(default=4096, ge=256)
    web_mode: Literal["snapshot", "online", "off"] = "snapshot"
    snapshot_path: str = "/workspace/inputs/web-snapshot.json"
    web_hosts: list[str] = Field(min_length=1, default_factory=lambda: [
        "store.steampowered.com", "steamcommunity.com", "thegameawards.com",
        "www.thegameawards.com", "en.wikipedia.org", "zh.wikipedia.org", "www.gamegrin.com"])


class TutorialAgent(BaseInstalledAgent):
    options_model = TutorialOptions
    capabilities = AgentCapabilities(base_url=True)
    MODEL_CONNECTION = ModelConnectionSpec(
        default_provider="openai",
        agent_provider_access=ProviderAccess(
            api_key_candidate_names=["OPENAI_API_KEY"],
            base_url_candidate_names=["OPENAI_BASE_URL"]),
        api_key_destination_names={"default": "OPENAI_API_KEY"},
        base_url_destination_names={"default": "OPENAI_BASE_URL"},
        supported_api_formats=[ModelApiFormat.OPENAI_CHAT_COMPLETIONS],
        default_api_format_by_provider={"default": ModelApiFormat.OPENAI_CHAT_COMPLETIONS})

    @staticmethod
    def name() -> str:
        return "tutorial-agent"

    def get_version_command(self) -> str:
        return "cat /workspace/agent-version.txt"

    async def install(self, environment) -> None:
        # 运行代码和依赖已烘焙进固定镜像；此处检查环境，不在 trial 内下载最新版。
        await self.exec_as_agent(environment,
            "python -c 'import agent.batch, openai, yaml; print(\"runtime ready\")'",
            cwd="/workspace")

    @with_prompt_template
    async def run(self, instruction, environment, context: AgentContext) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "instruction.md"
            source.write_text(instruction, encoding="utf-8")
            await environment.upload_file(source, "/workspace/inputs/evaluation.md")
        command = ["python", "-m", "agent.batch", "--instruction-file",
                   "/workspace/inputs/evaluation.md", "--output-dir", "/logs/agent/batch",
                   "--web-mode", self.options.web_mode, "--max-tool-rounds", str(self.options.max_tool_rounds),
                   "--context-window", str(self.options.context_window),
                   "--output-reserve", str(self.options.output_reserve),
                   "--web-hosts", *self.options.web_hosts]
        if self.options.web_mode == "snapshot":
            command.extend(["--snapshot", self.options.snapshot_path])
        if self.options.enable_subagents:
            command.append("--enable-subagents")
        env = dict(self.model_connection.env)
        env["OPENAI_MODEL"] = self.model_connection.model_id or self.model_name or ""
        # 搜索密钥独立于模型凭据；沿用 Harbor 中显式 --ae 优先于宿主机环境的规则。
        if self.options.web_mode == "online":
            search_key = self._get_env("BRAVE_SEARCH_API_KEY")
            if search_key:
                env["BRAVE_SEARCH_API_KEY"] = search_key
        # 指令以文件传递，模型名/密钥以环境变量传递，不拼进 shell 命令。
        await self.exec_as_agent(environment,
            shlex.join(command) + " > /logs/agent/runner.log 2>&1", env=env, cwd="/workspace")

    def populate_context_post_run(self, context: AgentContext) -> None:
        path = self.logs_dir / "batch/metrics.json"
        if not path.is_file():
            return
        metrics = json.loads(path.read_text(encoding="utf-8"))
        if metrics["usage_complete"]:
            children = metrics.get("delegated_usage") or {}
            context.n_input_tokens = metrics["prompt_tokens"] + children.get("prompt_tokens", 0)
            context.n_output_tokens = metrics["completion_tokens"] + children.get("completion_tokens", 0)
        context.metadata = {**(context.metadata or {}), "tutorial": metrics}

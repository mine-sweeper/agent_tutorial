"""将工具的路径权限绑定到当前会话，不使用可被另一次请求覆盖的全局目录。"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ToolScope:
    root: Path
    skills: Path

    def resolve(self, path: str, *, write: bool = False) -> Path:
        relative = Path(path)
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("path 必须是允许范围内的相对路径，不能包含 ..。")
        # skills/ 是公共资源的显式别名，不相对于会话工作目录。
        public = bool(relative.parts and relative.parts[0] == "skills")
        base = self.skills if public else self.root
        suffix = Path(*relative.parts[1:]) if public else relative
        target = (base / suffix).resolve()
        if not target.is_relative_to(base):
            raise ValueError("路径或符号链接越出当前允许目录。")
        if write:
            artifacts = self.root / "artifacts"
            if (public or artifacts.is_symlink() or not target.is_relative_to(artifacts)
                    or target == artifacts):
                raise ValueError("write_file 只能写入当前 Session 的 artifacts/。")
        return target

    def prompt(self) -> str:
        return f"""# 当前 Session 的文件访问范围
当前会话工作区根目录：{self.root}
公共 Skill 目录：{self.skills}，只读，不属于任何 Session。
操作文件前核对路径：本次任务材料只能来自当前会话，不能访问其他会话或原始附件库。
read_file 的 inputs/...、artifacts/...、tmp/... 相对于当前会话根目录；
skills/... 是公共 Skill 目录的只读别名，包含正文、参考资料、模板和脚本。
write_file 只能写当前会话 artifacts/；禁止通过绝对路径、.. 或符号链接越界。
exec 从当前会话根目录启动；执行公共 Skill 脚本时使用 {self.skills}/ 下的绝对路径。
命令中的临时文件放在 tmp/，交付物放在 artifacts/；不修改 inputs/ 或公共 Skill。
应用规则不授予其他路径权限；执行命令前也要核对其中的输入、输出和脚本路径。"""


_scope: ContextVar[ToolScope | None] = ContextVar("tool_scope", default=None)


def current_scope() -> ToolScope | None:
    return _scope.get()


@contextmanager
def bind_scope(scope: ToolScope):
    token = _scope.set(scope)
    try:
        yield
    finally:
        _scope.reset(token)

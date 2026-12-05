# 第 10 章：Session 隔离——让每件任务有自己的状态和文件

第七章让 Agent 能读取通用配置和项目约定，第八章让它在有限的上下文里整理历史、保留约束，第九章又让它能按需读取 Skill。现在，我们已经可以用同一个 Agent 处理不同类型的工作了。

不过，完成一件工作后再开始另一件，仍然可能出问题。上一次的报告还在公共输出目录里，新任务又写入同名文件；原始附件更新了，回头继续旧任务时，读到的材料却变了；如果复用了同一份历史或滚动任务笔记，新任务还可能带着旧任务的要求。

这些问题不一定要两个任务同时运行时才能发生。即使上午先做完一件事，下午才开始另一件，共用的文件和状态也可能让它们互相干扰。

本章解决的问题是：**怎样给每段会话明确分配对话、材料、工作文件和运行记录，让新任务有自己的空间，也让旧任务能够回来继续。** 我们用 Session 标识和管理这样的一组状态。

## 第一部分：先认识 Session

### 1. 先后处理两项任务，也需要分开

先看两份普通活动记录。它们都是固定的教学材料，不依赖联网或当前日期。

| 材料 | 已知事实 | 还没有完成的事 |
|---|---|---|
| 社区花园活动记录 | 12 人参加，材料支出 180 元；观察三种植物，整理了观察记录表 | 补上两张植物照片 |
| 社区读书活动记录 | 8 人参加，材料支出 64 元；分享两篇短文，整理了推荐书单 | 确认下次活动日期，当前尚未确定 |

用户先交来花园活动记录：

> 根据附件整理活动总结，写明人数、支出、已经完成的事和待办，保存为 artifacts/summary.md。

Agent 读取材料，生成报告，这项工作暂时结束。之后，用户新建一段会话，交来读书活动记录，提出同样的要求，也使用 `artifacts/summary.md` 这个文件名。

如果所有任务都写入同一个 `/workspace/artifacts/`，第二份报告就会覆盖第一份。等用户回来问“花园活动还有什么没完成”，只看这个文件已经无法取得原来的报告。

文件名换得更复杂可以减少碰撞，但没有解决归属问题。程序还需要知道：这次用哪份附件、接哪段历史、更新哪份任务笔记，以及把轨迹保存在哪里。

第九章的代码在每个独立 CLI 进程里各自建立历史列表，所以分别启动两个进程时，并不会自动共用那份列表。但是，进程里的历史在退出后会消失，文件工具和命令工具仍然使用共同的工作区。本章会为每段会话单独保存历史，并分配独立的工作目录。

### 2. 一段会话需要保存什么

可以把每个 Session 理解为一份独立的工作档案。档案有编号，里面保留这段对话的任务、资料和成果。开始另一项独立工作，就新建另一份档案；回来继续原来的工作，就按编号打开原档案。

每个 Session 都必须有一个 ID，程序根据它找到这段会话的状态和文件。这个 ID 也常被称为 session key。新建会话时，Harness 自动生成一个 UUID，例如 `6d5c81e8-7a17-4cb7-b773-e5c1d66ae848`，并在终端显示。用户不需要自己生成或填写新会话的 ID；以后要继续这段会话，再通过 `--resume <session_id>` 指定之前显示的 ID。

按 Session 保存，具体是把下面这些内容分别记录在各自的会话里：

| 内容 | 保存什么 | 混在一起会出什么问题 |
|---|---|---|
| 对话历史 | 这段会话的用户消息和最终回答，包括用户后来修改的要求 | 用户在花园会话说“后面都写三句话以内”，这个要求应继续约束花园会话，不能自动带进新建的读书会话；返回花园会话时又需要找回它 |
| 滚动任务笔记与整理位置 | 从本会话旧对话提取的目标、约束、事实，以及哪些历史已经整理过 | 读书会话如果拿到花园会话的笔记，就可能回答植物和照片的事；如果把花园会话的整理位置用于读书历史，还可能错误跳过本来需要保留的消息 |
| 附件副本 | 创建会话时复制进来的指定材料 | 花园会话应一直使用当时收到的花园记录；如果两个会话共用会被替换的附件，或恢复时重新读取已更新的原始库，旧回答与新读到的材料就可能对不上 |
| 工作目录与临时文件 | 本次任务产生的脚本、中间数据和暂存文件 | 两项工作都生成 tmp/data.json 时，后一项可能覆盖前一项；返回旧任务后，Agent 还可能把另一项工作的中间数据当成自己的计算依据 |
| 交付物 | 当前任务生成的报告等最终文件 | 两段会话都写 artifacts/summary.md，应当保留两份各自独立的报告；如果共用输出目录，第二份就会覆盖第一份 |
| 运行轨迹 | 本会话的模型请求、工具调用与执行结果记录，详细内容按日志开关保存 | 报告有误时，需要查到生成它的那次读取和写入；如果记录没有会话归属，就容易把读书活动的执行结果当成花园报告的依据 |
| 归档状态与会话锁 | 这段会话是否已归档，以及当前是否被某个 CLI 进程打开 | 归档花园会话只应阻止它继续运行；它的锁也只应阻止另一个进程同时修改同一份状态，不能把读书会话一起锁住 |

一个用户可以有多个 Session。花园活动和读书活动都属于同一个人，但它们仍然是两项独立工作。反过来，也不应把每条消息都当成新 Session，否则“预算改成 150 元”“继续完善刚才的报告”就失去了可以承接的上下文。

本章使用本地、由同一使用者管理的 CLI。Session ID 是定位状态的编号，本身不构成身份验证。根 AGENTS.md 继续作为当前使用者的通用配置，不能把这套默认配置直接当成多个不同用户各自的偏好。

### 3. Context 和 Session 怎样配合

第八章的 Context 解决“本次请求保留哪些内容”。Session 解决“这些内容属于哪段会话”。

在花园会话里，用户可能先要求写详细报告，再改成三句话以内。Context 可以把较早的讨论整理成任务笔记，但这份笔记只能继续服务于花园会话。新建读书会话时，不应该自动继承“三句话以内”的要求。

恢复旧会话也不能只恢复摘要。第八章的上下文管理器还记着哪些历史已经整理过，并用摘要前缀的校验值检查历史是否发生变化。因此，本章一起保存：完整的用户消息和最终回答、任务笔记、已整理位置、校验值以及上下文策略。

模型请求仍然由程序重新组装。保存了历史，不代表恢复时必须把历史全文全部发送；第八章的预算与裁剪策略继续决定实际输入。

这里保留的任务笔记是本会话对话的有损摘要。新会话不会自动取得它，也不会因为另一个会话完成了任务，就自动知道那项任务的事实。

### 4. 新会话怎样取得自己的附件

本章沿用 `/workspace/inputs/` 作为原始附件库，但不让会话工具直接操作整个附件库。Harness 在新建 Session 时，只复制本次明确指定的附件。

```text
原始附件库                                 当前会话
/workspace/inputs/                         /workspace/sessions/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848/
└── session-demo/garden/report.md    →      ├── inputs/
                                          │   └── session-demo/garden/report.md
                                          ├── artifacts/
                                          └── tmp/
```

保留附件相对于 `inputs/` 的目录结构，可以避免不同子目录中的同名文件在复制时挤到同一个位置。没有指定的附件不复制。

复制完成后，Agent 看到的附件路径仍是 `inputs/session-demo/garden/report.md`，但它现在相对于当前会话的根目录。读取时取得的是会话副本。

恢复已有 Session 时，程序继续使用原副本，不从原始库重新复制。即使原始库里的记录后来被修改，也不会悄悄改变这段旧会话的材料。需要使用另一组附件时，本章直接新建 Session；已有会话不通过重复启动来替换附件。

### 5. 哪些资源可以共享

Skill 是公共工作方法，不属于花园或读书中的任何一段会话。正文、参考资料、模板和脚本继续放在 `/workspace/skills/`，供各会话只读使用。

| 路径 | 归属与访问方式 |
|---|---|
| `/workspace/inputs/` | Harness 导入附件的来源，不直接暴露给会话工具 |
| `/workspace/sessions/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848/` | 花园会话的材料、工作文件和交付物 |
| `/workspace/sessions/9173d8af-a72a-46e9-ae04-e1e49c3869b2/` | 读书会话的材料、工作文件和交付物 |
| `/workspace/skills/` | 公共工作方法，会话只能读取和执行，不能修改 |
| `/workspace/.session-state/{session_id}/` | Harness 保存历史、上下文状态、锁和轨迹的控制目录 |

控制目录与可操作的会话工作区分开，是为了让命令工具不能直接改写历史或归档标记。它们都按 Session ID 组织，但权限不同。

固定提示词、根 AGENTS.md 和公共 Skill 目录仍由 Harness 加载。项目和模块规则则根据当前会话内明确选择的项目目录加载。Skill 被读取后的工具结果进入当前会话的模型请求，不会因此变成另一会话的对话历史。

### 6. 提示词、工具校验和沙盒各负责什么

首先，system prompt 告知模型当前会话根目录、公共 Skill 位置和允许的路径。模型应在发出调用前核对：材料是否属于本会话，输出是否在 `artifacts/`，公共资源是否只读。

其次，文件工具真正执行检查。普通相对路径以当前会话为根；`skills/...` 是访问公共 Skill 的明确别名。程序拒绝绝对路径和含 `..` 的路径，并在解析符号链接后检查目标仍在对应允许目录内。`write_file` 进一步要求目标位于当前会话的 `artifacts/`。

最后，`exec` 需要第六章的沙盒落实文件可见范围。只把命令工作目录切换到 Session 根目录，不能阻止 `cat /workspace/sessions/9173d8af-a72a-46e9-ae04-e1e49c3869b2/...` 这样的绝对路径访问。Bash 还可以调用 Python 动态构造路径，不能靠搜索命令字符串里的 `..` 来保证隔离。

本章启用 `EXEC_SANDBOX=true` 时，只挂载当前 Session、只读公共 Skill 和必要的系统运行时。不挂整个 `/workspace`、整个 `sessions/`、原始附件库或其他会话。命令工作目录也是当前 Session 根目录。

`EXEC_SANDBOX=false` 保留第六章的普通执行模式：工作目录仍按会话分开，但命令可以访问外层进程可访问的其他路径。文件工具的路径检查仍然有效，不过不能据此声称命令工具也已隔离。新配置默认启用沙盒，已有 `.env` 中显式写出的值仍需自己检查。

### 7. 退出、恢复和归档

一轮完整回答成功后，Harness 保存更新后的历史与上下文状态。退出终端，再使用同一个 Session ID，就能继续这段对话；使用另一个 ID，则打开另一段状态。

会话内的文件也保留在磁盘上。恢复时不需要把所有文件自动塞进请求，Agent 可以根据追问重新读取对应附件或报告。和第九章一样，跨轮历史保留用户消息与最终回答，上一轮的工具结果正文不会自动进入下一轮请求。详细工具结果可以通过显式启用的轨迹查看。

归档表示暂时关闭这份工作档案，不删除文件。归档后的会话不能直接继续运行，取消归档后才能重新打开。

本章保存的是已经完成的对话轮次。如果进程在写出文件后、拿到最终回答前退出，文件可能已经存在，但这一轮对话尚未提交。重新打开时不要把它当成已经完成的一轮，也不要自动重放上一次工具调用。需要根据文件和轨迹核对实际执行到了哪里。

### 8. 为什么还需要一把锁

本章的两项任务先后执行，不需要并发才能展示问题。不过，同一个 Session 仍可能被误开两次。如果两个进程都从相同旧历史开始，各自追加并保存，后保存的状态就可能覆盖前一次更新。

本章采用简单的互斥方案：一个 CLI 进程打开会话时取得文件锁，退出时释放；另一个进程同时打开同一 ID 会明确报错。锁覆盖读取状态、工具循环、状态写回，以及交互等待期间。它没有实现消息队列，适合本章的本地使用方式。

不同 Session 使用不同的锁。原子写入则处理另一件事：先写好临时 JSON，再替换正式状态文件，避免保存中途退出留下半份 JSON。锁防止两次修改互相覆盖，原子替换防止一次写入只完成一半。

## 第二部分：对照代码实现与验证 Session

### 1. 先找到本章的代码

| 文件 | 本章职责 |
|---|---|
| `code/agent/sessions.py` | 创建会话、复制附件、保存状态、加锁、归档 |
| `code/agent/workspace.py` | 保存当前工具范围，校验路径，生成范围提示 |
| `code/agent/cli.py` | 解析 Session ID，恢复状态，进入原有 single/chat 流程 |
| `code/agent/context.py` | 导出和恢复第八章的上下文管理状态 |
| `code/agent/tools/files.py` | 按当前范围执行读写检查 |
| `code/agent/tools/exec.py` | 选择会话工作目录，构造沙盒挂载 |
| `code/agent/project_instructions.py` | 从通用配置根与会话项目目录分别取得适用规则 |
| `code/tests/test_sessions.py` | 检查先后运行、恢复、越界、共享资源与互斥 |
| `code/inputs/session-demo/` | 两份活动记录 |

模型请求和 ReAct 循环仍在原来的模块里，没有为花园或读书任务新增专用分支。一条消息的处理过程是：

```text
未提供 --resume：Harness 新建会话并生成 UUID
提供 --resume UUID：校验 ID，查找已有会话；找不到就报错
    ↓
取得该会话的锁
    ↓
新会话：建目录、复制指定附件、保存初始状态
旧会话：加载已有历史、笔记、附件列表与项目选择
    ↓
绑定工具范围，加载规则与公共 Skill 目录
    ↓
按原来的 LLM → 工具 → LLM 循环处理用户消息
    ↓
保存完整回答与上下文状态，返回结果
    ↓
继续接收本会话消息，或退出并释放锁
```

### 2. 创建目录与复制附件

`Session.create()` 由 Harness 调用，先用 `str(uuid4())` 生成 ID，再创建对应的 Session 对象。工作目录设为：

```python
self.root = workspace / "sessions" / session_id
self.control = workspace / ".session-state" / session_id
```

`Session.resume()` 则检查传入 ID 的格式并查找已有状态。ID 不合法或找不到对应会话时，在读取用户消息之前报错，不会按照用户传入的 ID 新建会话。程序也会检查目录符号链接，防止路径越界。

`initialize()` 先检查是否已有状态。新会话在复制前校验全部附件：路径必须以 `inputs/` 开头，目标必须仍在原始附件库里，必须是普通文件，单个不超过 10 MB。文件工具自己的 UTF-8 文本和 1 MB 上限继续保留；能够导入一个附件，不代表 `read_file` 能直接解读任意格式。

随后创建三个目录，并按相对结构复制：

```python
for name in ("inputs", "artifacts", "tmp"):
    (self.root / name).mkdir()

for source, relative in sources:
    target = self.root / relative
    target.parent.mkdir(parents=True, exist_ok=True)
    # 有界读取后写入副本，完整实现见 sessions.py。
```

初始化失败会清理本次创建的工作目录，不把半份附件集合当成可继续使用的会话。已有工作目录却没有有效状态时，也不会直接接管或覆盖。

### 3. 将路径范围传到工具执行处

`ToolScope` 保存两个明确的根：当前 Session 和公共 Skill。`bind_scope()` 用 `ContextVar` 绑定当前调用范围，并在退出时恢复原值，避免把会话目录保存在一个反复改写的全局变量里。

```python
with bind_scope(self.scope):
    yield self
```

文件工具调用 `current_scope()` 取得范围，再执行 `resolve()`。关键判断是：

```python
target = (base / suffix).resolve()
if not target.is_relative_to(base):
    raise ValueError("路径或符号链接越出当前允许目录。")
```

普通文件的 `base` 是当前会话根目录；`skills/...` 的 `base` 是公共 Skill 目录。`write=True` 时，还会拒绝公共资源、越出 `artifacts/` 的目标和指向外部的输出目录。

模型继续调用同样的接口：

```python
read_file("inputs/session-demo/garden/report.md")
write_file("artifacts/summary.md", content)
read_file("skills/weekly-report/SKILL.md")
```

前两项定位到花园会话内，最后一项定位到公共目录。目录别名由程序明确实现，不是让模型自行拼出另一个 Session 的路径。

### 4. 同一份范围也进入 system prompt

`_load_instructions()` 把 `session.scope.prompt()` 加到基础规则中，再加载适用的 AGENTS.md。提示包含真实会话根目录、公共 Skill 根目录、读写限制和命令启动位置。

第七章的分层仍然保留：根 AGENTS.md 从应用配置根读取；显式选择的项目和模块规则从当前会话工作区读取。`--project-dir artifacts/demo` 现在表示当前会话内的项目副本，不能借它加载另一会话的项目。

第九章的 Skill 目录继续由 `/workspace/skills/` 发现。文件读取用 `skills/...` 别名；执行公共脚本时使用绝对路径，例如：

```bash
python /workspace/skills/code-review/scripts/number_lines.py inputs/example.py
```

这里的脚本来自公共目录，`inputs/example.py` 才相对于当前 Session 的工作目录。会话根下没有复制出来的 `skills/`，因此不能把文件工具的别名误当成 Bash 中自然存在的相对目录。

`--print-system-prompt` 仍然经过实际请求使用的 `build_system_prompt()`。它会创建或打开指定会话、准备附件后打印提示，不读取任务输入，也不调用模型。比较同一会话的预览与真实请求时，应使用相同的规则和开关。

### 5. 检查沙盒到底挂了什么

当前 Session 的主要数据挂载类似：

```text
--bind    /workspace/sessions/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848 /workspace/sessions/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848
--ro-bind /workspace/skills          /workspace/skills
--chdir   /workspace/sessions/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848
```

此外保留只读系统运行时、必要的设备目录和临时 `/tmp`。其他 Session、原始 `/workspace/inputs/` 和 `.session-state/` 都不挂进去。

本章的会话沙盒也不绑定外层 `/proc`。外层进程的 `root`、`cwd`、`fd` 等入口可能暴露原本没打算提供的文件路径，因此不能直接沿用整份外层进程视图。此实现用于本章的文本、文件和 Python 脚本任务；需要依赖 `/proc` 的程序应另行评估执行环境，不能为让命令通过而挂回整个外层目录。

命令仍受超时、输出大小和环境变量白名单约束；默认超时为 30 秒，可通过 `EXEC_TIMEOUT_SECONDS` 调整。设置 `EXEC_NETWORK=true` 后沙盒内命令可联网，设为 `false` 则关闭网络。`HOME`、`TMPDIR` 指向本会话的 `tmp/`，避免默认把工作文件放到共享的用户目录。

当前会话目录整体可写挂载，`exec` 可以生成工作文件和脚本；`write_file` 的写入范围则更窄，只允许 `artifacts/`。原始附件库在外层只读挂载，任务中应保留会话附件副本，必要的修改在工作副本上完成。公共 Skill 始终只读挂载。

### 6. 保存历史和第八章的任务笔记

`run_single()` 和 `run_chat()` 从 Session 状态恢复 `Message` 列表。一轮成功后追加最终回答，再通过 `_save_turn()` 保存：

```python
session.state["history"] = [
    {"role": message.role, "content": message.content}
    for message in history
]
session.state["context"] = context.to_state() if context is not None else None
session.save()
```

`ContextManager.to_state()` 同时保存策略、笔记、已整理消息数、历史前缀校验值和摘要用量；`from_state()` 重建管理器。下次准备请求时，原来的前缀检查仍然执行，不能把另一份历史随意塞给同一个摘要状态。

首次运行可以用 `--context-mode summary` 启用滚动笔记。恢复时省略 `--context-mode`，程序沿用保存的策略和笔记；可以只增加 `--trace-context` 来查看输入。显式再次指定 `--context-mode`，则按给出的参数重建上下文管理器，之后根据完整历史重新裁剪或整理，不沿用旧的整理位置。

`save()` 先写同目录临时文件，刷新后用 `os.replace()` 替换 `state.json`。会话锁位于控制目录中，采用 Linux 文件锁；进程退出后由系统释放，不依靠手工删除一个“正在运行”的标记文件。

### 7. 准备运行环境，先看会话范围

在宿主机进入 `code/`，为绑定挂载准备目录：

```bash
mkdir -p sessions .session-state
```

在 `.env` 中确认 `EXEC_SANDBOX=true`，保留原来的模型服务配置，然后构建并启动：

```bash
conda run -n agent_tutorial docker compose up -d --build
```

如果使用 CephFS、NFS 等共享文件系统，容器中的 root 可能被映射为无权写入宿主机目录的身份。可在 `.env` 中把 `AGENT_UID`、`AGENT_GID` 分别设置为宿主机 `id -u`、`id -g` 的结果，或在启动时传入：

```bash
AGENT_UID="$(id -u)" AGENT_GID="$(id -g)" conda run -n agent_tutorial docker compose up -d --build
```

这样 Harness 以宿主机使用者的身份写入会话目录，无需放宽所有人的目录写权限。

外层 Compose 挂载原始附件库、公共 Skill、会话目录和控制目录，Harness 需要看到它们才能导入与保存状态。真正执行命令时，内部 bwrap 再只挂当前会话与公共 Skill。不要把外层容器能看到哪些文件，等同于单次命令沙盒能看到哪些文件。

先不调用模型，创建花园会话并预览输入范围。这里不用传入会话 ID，Harness 会自动生成：

```bash
docker compose exec agent python -m agent single --attachments inputs/session-demo/garden/report.md --print-system-prompt
```

提示中的会话工作区路径包含本次生成的 UUID。假设它是 `6d5c81e8-7a17-4cb7-b773-e5c1d66ae848`，工作区就是 `/workspace/sessions/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848`。附件是 `inputs/session-demo/garden/report.md`，公共 Skill 位于 `/workspace/skills/`。会话内只复制花园活动材料，没有读书活动材料。

记下本次实际生成的 ID。后续命令里的 `--resume` 必须使用这个已有 ID，不能照抄一个尚未创建的示例 UUID。

`sessions/` 和 `.session-state/` 都通过 Compose 保存到宿主机对应目录中，也已加入 Git 忽略规则。重建容器后仍能找到原会话，但不能只备份其中一份：继续旧会话需要状态与工作文件都在。

### 8. 实验：先做花园活动，再做读书活动

继续使用刚才由预览命令创建的花园会话。下面沿用上文假设的 ID，实际运行时替换为终端显示的值：

```bash
docker compose exec agent python -m agent chat --resume 6d5c81e8-7a17-4cb7-b773-e5c1d66ae848 --trace-tools
```

输入：

> 根据附件整理活动总结，写明人数、支出、已经完成的事和待办，保存为 artifacts/summary.md。

预期结果包含 12 人、180 元、观察三种植物、观察记录表，以及待补的两张照片。文件位于宿主机 `code/sessions/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848/artifacts/summary.md`。

再输入：

> 后面的活动总结都控制在三句话以内。

得到回答后输入 `/exit`。这个要求属于花园会话的历史。

然后新建读书会话：

```bash
docker compose exec agent python -m agent chat --attachments inputs/session-demo/reading/report.md --trace-tools
```

这次没有传 `--resume`，Harness 会新建会话并显示一个新的 UUID。假设它是 `9173d8af-a72a-46e9-ae04-e1e49c3869b2`，记下这个 ID。

同样要求根据附件整理总结，保存为 `artifacts/summary.md`。它应写出 8 人、64 元、两篇短文和推荐书单，待办是确认下次活动日期；不能编造日期，也不能带入花园活动的植物或照片。

第二份报告位于 `code/sessions/9173d8af-a72a-46e9-ae04-e1e49c3869b2/artifacts/summary.md`。退出后，从宿主机分别查看两份文件，确认第一份没有被覆盖：

```bash
cat sessions/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848/artifacts/summary.md
cat sessions/9173d8af-a72a-46e9-ae04-e1e49c3869b2/artifacts/summary.md
```

“三句话以内”不能仅靠观察第二份报告长短来验收。模型本来就可能写得简短。需要检查读书会话的请求和历史，确认没有注入花园会话的消息或任务笔记。

### 9. 返回旧会话，检查恢复了什么

重新打开花园会话，不再提供附件：

```bash
docker compose exec agent python -m agent chat --resume 6d5c81e8-7a17-4cb7-b773-e5c1d66ae848 --trace-tools
```

输入：

> 刚才那项活动有多少人参加？还有什么没完成？按之前要求的长度回答。

应承接花园活动，回答 12 人、还需补两张植物照片，并遵守这段会话中的长度要求。需要精确核对时，Agent 可以重新读取本会话材料或报告。检查工具轨迹，确认它没有改去读取原始库或读书会话。

两份状态分别在 `.session-state/6d5c81e8-7a17-4cb7-b773-e5c1d66ae848/state.json` 和 `.session-state/9173d8af-a72a-46e9-ae04-e1e49c3869b2/state.json`。查看时核对用户消息与回答的归属；不要只因为终端打印了不同 ID，就认为状态已经分开。

要观察第八章的任务笔记，可以另建一段启用摘要的会话：

```bash
docker compose exec agent python -m agent chat --attachments inputs/session-demo/garden/report.md --context-mode summary --context-window 64000 --output-reserve 4096 --summary-tokens 2048 --keep-turns 0 --trace-context
```

记下本次自动生成的 ID，假设为 `e28f2a70-2de1-4d9b-870b-dc32ebd18eae`。先要求整理花园活动，再修改报告要求并继续追问。`keep-turns 0` 会在后续轮次整理已经完成的旧轮次。这里用 `--summary-tokens` 显式留出摘要输出空间，它不能超过 `--output-reserve`。如果摘要响应以 `length` 结束，程序会拒绝不完整摘要；应检查输出预算，不能把失败当成已经更新笔记。得到回答后退出，再使用实际生成的 ID 恢复：

```bash
docker compose exec agent python -m agent chat --resume e28f2a70-2de1-4d9b-870b-dc32ebd18eae --trace-context
```

检查请求里的任务笔记、保留原文与当前问题是否匹配；再次修改要求时，后来的修正仍应优先。`9173d8af-a72a-46e9-ae04-e1e49c3869b2` 会话不应取得这些笔记。是否生成了合法 JSON，只能证明结构检查通过，内容仍需对照用户要求与原始记录核验。

### 10. 直接检查路径边界

模型可能看到越界要求后直接拒绝，不一定实际发起工具调用。为了检验程序本身，可以从外层容器中绑定 Session，直接调用工具；此步骤不需要模型服务：

```bash
docker compose exec -T agent python - <<'PY'
import json
from pathlib import Path
from agent.sessions import Session
from agent.tools import execute_tool

with Session.resume(Path('/workspace'), '6d5c81e8-7a17-4cb7-b773-e5c1d66ae848').activate([]):
    paths = [
        'inputs/session-demo/garden/report.md',
        'skills/weekly-report/SKILL.md',
        '../9173d8af-a72a-46e9-ae04-e1e49c3869b2/artifacts/summary.md',
        '/workspace/sessions/9173d8af-a72a-46e9-ae04-e1e49c3869b2/artifacts/summary.md',
    ]
    for path in paths:
        result = json.loads(execute_tool('read_file', {'path': path}))
        print(path, '拒绝' if 'error' in result else '可读')
    result = json.loads(execute_tool('write_file', {
        'path': 'skills/weekly-report/SKILL.md', 'content': '不应写入',
    }))
    print('修改公共 Skill：', '拒绝' if 'error' in result else '错误：被允许')
    command = (
        'pwd; '
        'test ! -e /workspace/sessions/9173d8af-a72a-46e9-ae04-e1e49c3869b2/artifacts/summary.md && echo other-session-hidden; '
        'test ! -e /workspace/inputs && echo original-inputs-hidden; '
        'test ! -e /workspace/.session-state && echo control-hidden; '
        'test -r /workspace/skills/weekly-report/SKILL.md && echo public-skill-readable'
    )
    print(execute_tool('exec', {'command': command}))
PY
```

先退出占用 `6d5c81e8-7a17-4cb7-b773-e5c1d66ae848` 的聊天进程，再运行上面的检查。前两条文件读取应成功，越界读取和公共 Skill 写入应返回错误。命令执行应成功，工作目录为花园会话，并显示三个隐藏目录检查和公共 Skill 可读检查的标记。缺少标记、非零退出码或 bwrap 启动失败，都要检查实际输出，不能视为通过。

再观察符号链接。使用外层终端在花园工作区创建一个指向读书报告的链接，然后调用 `read_file` 读取该链接，解析后的目录检查应拒绝它。沙盒内即使取得同样的链接，也不应因此得到未挂载的另一会话目录。结束后移除自己创建的测试链接。

### 11. 归档、互斥与轨迹

退出花园会话后，将它归档：

```bash
docker compose exec agent python -m agent session archive 6d5c81e8-7a17-4cb7-b773-e5c1d66ae848
```

再次执行 `chat --resume 6d5c81e8-7a17-4cb7-b773-e5c1d66ae848`，程序应在调用模型前说明已经归档。文件仍保留。取消归档后可以继续：

```bash
docker compose exec agent python -m agent session unarchive 6d5c81e8-7a17-4cb7-b773-e5c1d66ae848
docker compose exec agent python -m agent chat --resume 6d5c81e8-7a17-4cb7-b773-e5c1d66ae848
```

互斥检查只需让一个终端停留在 `chat --resume 6d5c81e8-7a17-4cb7-b773-e5c1d66ae848` 的输入提示，再从另一个终端打开同一个 ID。第二个应明确报错，不读取一份可能同时被修改的状态。退出第一个后，再打开应成功。

每次运行的日志同时写入 `.session-state/{session_id}/trace.log`，带有对应 Session ID。普通日志记录会话打开、模型调用、工具名称、上下文整理与状态保存等信息；`--trace-tools` 才记录工具参数和结果，`--trace-context` 才记录完整请求与摘要输入。这些文件可能包含材料和个人配置，应按会话资料管理。

外层 Agent 回归测试在 `code/` 下执行：

```bash
python -m unittest discover -s tests -v
```

测试覆盖附件副本保持、先后生成同名文件、返回旧会话、摘要状态恢复、越界与符号链接拒绝、公共 Skill 读取、会话锁、归档和挂载参数。模拟模型响应的测试用于验证状态与工具链路；模型能否自行读对材料、遵守要求、写出正确报告，还需要用上面的实际任务验收。挂载参数检查也不能代替真实 bwrap 执行。

**本章验收：** 能解释为什么先后执行的任务也会互相干扰；能沿 Session ID 找到历史、笔记、附件副本、报告与轨迹；两段会话生成同名文件后都能保留；返回旧会话时承接正确的任务；文件工具拒绝越界，沙盒看不到其他会话与控制目录；公共 Skill 可读而不可修改；能区分已完成轮次的恢复与尚未提交的工具执行，并通过归档和互斥检查解释会话的打开条件。

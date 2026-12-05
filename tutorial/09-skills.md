# 第 9 章：Skill——把重复流程做成按需加载的能力包

第七章让 Agent 能读取通用配置和项目约定，第八章让它在有限的上下文里保留目标、约束和必要证据。现在，它知道正在处理哪个项目，也能根据问题选择材料了。

但“知道项目要求”与“知道这类工作该怎样做”还有一段距离。每次让 Agent 审查代码，你可能仍要重新交代：先看改动，再核对相关规则和测试，对怀疑的问题找证据，最后按文件与行号报告。整理周报时，又要重复另一套要求：分清已完成和进行中，不把计划写成成果，保留未解决的阻塞项。

把这些流程全部放进 system prompt，确实能让模型每次看到它们；但回答“水为什么会结冰”时，代码审查清单并没有用。流程越多，固定输入越长；修改一套方法时，也容易碰到其他任务的要求。

本章解决的问题是：**把常用工作方法独立维护，让 Agent 知道有哪些方法，在任务需要时再读取具体步骤和资源。** 我们把这样组织起来的工作方法称为 Skill。

## 第一部分：先认识 Skill

### 1. 给 Agent 一份可以按需翻阅的操作手册

先看一份代码审查任务：

> 帮我审查报名统计项目的这份改动，看看是否引入回归。请给出有证据的问题，不要修改被审查的代码。

第七章的项目规则可以告诉 Agent：报名状态有哪些，CSV 要支持哪些编码，测试从哪里运行。但审查还需要一套工作方法：从 diff 缩小范围，比较修改前后的行为，结合规则找出预期，再用最小输入核对问题。

这套方法可以用于报名项目，也可以用于其他 Python 项目。具体业务口径从对应项目取得，通用审查流程独立保存，更新时不必修改每个项目的 AGENTS.md。

Skill 像一份操作手册。封面介绍它适合什么工作，正文列出步骤，附录提供详细清单，还可以附带模板和脚本。Agent 先看到手册目录，遇到适合的任务才翻开相应的一本，继续按需要找附录。

这里发生的是程序向模型提供新的任务指导，不是重新训练模型。模型仍然需要理解这些指导，并利用当前工具和材料完成工作。

### 2. 它与已有组件怎样分工

| 组件 | 主要职责 | 代码审查中的例子 |
|---|---|---|
| 固定 system prompt | 应用必须维持的基本行为 | 不编造测试结果，依据实际输出判断成功 |
| 工作区根 AGENTS.md | 当前 Agent、用户与协作配置 | 默认中文，重要结论给出依据 |
| 项目和模块 AGENTS.md | 适用目录的业务与工程约定 | 未知报名状态须报错，CSV 支持带 BOM 的 UTF-8 |
| Tool | 程序提供的可执行动作 | read_file 读取文件，exec 运行测试 |
| Skill | 某类工作的步骤、参考资料与结果要求 | 比较 diff、核对行为、复现问题、组织审查报告 |
| 用户当前请求 | 本次目标、范围和交付要求 | 只审查指定改动，不修改代码 |

同一个 Skill 可以使用多个工具，同一个工具也可以服务于多种 Skill。审查 Skill 告诉模型怎样组织检查；执行命令的能力来自 `exec`，文件能否读取、命令能否访问网络，继续由程序和运行环境决定。

项目约定与 Skill 还会相互补充：清单提醒检查输入编码，项目规则说明这个项目确实承诺支持 BOM。不能只凭通用清单，就替所有项目增加从未承诺过的输入格式。

### 3. 一个 Skill 的目录里放什么

本章的代码审查 Skill 放在 `code/skills/code-review/`，容器中的位置是 `/workspace/skills/code-review/`：

```text
skills/
├── code-review/
│   ├── SKILL.md
│   ├── references/
│   │   └── checklist.md
│   ├── scripts/
│   │   └── number_lines.py
│   └── assets/
│       └── report-template.md
└── weekly-report/
    ├── SKILL.md
    ├── references/status-rules.md
    └── assets/report-template.md
```

Agent Skills 格式中，一个 Skill 至少包含 `SKILL.md`，它由 YAML 元信息和 Markdown 正文组成；`references/`、`scripts/`、`assets/` 是组织可选资源的常见目录。资源可以增减，不必为了目录齐全而添加没有用途的文件。[Agent Skills 格式规范](https://agentskills.io/specification)

| 内容 | 放什么 | 什么时候使用 |
|---|---|---|
| SKILL.md 的元信息 | 名称、用途和适用时机 | 生成简短目录，帮助模型选择 |
| SKILL.md 的正文 | 输入条件、操作步骤、输出要求、停止条件 | 当前任务需要该 Skill 时 |
| references/ | 较详细的规则说明与专项清单 | 正文指引且当前检查需要时 |
| scripts/ | 可以运行的程序 | 某一步适合用程序完成时 |
| assets/ | 输出模板、静态数据等资源 | 生成对应结果或查阅数据时 |

模板是一种静态资源，脚本是一段可执行代码，参考清单是供模型理解的文字。将它们放在一起便于维护，但使用方式各不相同。

### 4. 元信息怎样帮助模型选择

`SKILL.md` 开头的两个 `---` 包住 YAML 元信息。以代码审查为例：

```yaml
---
name: code-review
description: >-
  审查代码改动是否引入功能缺陷或违反适用的项目约定，使用改动前后的代码、测试和复现结果提供证据。
  用户要求审查 diff、检查一份代码改动或查找回归问题时使用；普通编程概念问答不使用。
---
```

`name` 是程序与模型共同使用的标识；本章要求它与目录名相同，使用小写英文字母、数字和单个连字符，最长 64 个字符。`description` 要同时说明“做什么”和“何时用”，本章接受 1 到 1024 个字符的非空描述。`>-` 是 YAML 的多行文本写法，可以将这几行描述组合成一段文字。

假如描述只有“帮助处理代码”，模型很难判断解释 Python 语法、修改函数和审查改动是否都要加载它。现在的描述明确了任务与范围，正文还没进入上下文，模型已经能作出较有依据的选择。

格式规范还定义了 `license`、`compatibility`、`metadata` 等可选字段，以及实验性的 `allowed-tools`。本章的程序只读取 `name` 和 `description`，不会因为文件写了工具名称就替它注册工具或授予权限。不同客户端的扩展字段也不能直接当成本实现支持的开关。[元信息字段说明](https://agentskills.io/specification)

### 5. 正文怎样写成可执行的工作方法

元信息之后是 Markdown 正文。下面是本章代码审查 Skill 的完整正文：

```markdown
# 代码审查

## 输入与范围

需要明确的改动范围，以及 diff 或改动前后版本。缺少材料时先说明缺什么，不能推断尚未读取的代码。
审查期间不修改被审查的代码。需要运行测试时，在 artifacts/ 下准备副本。

## 步骤

1. 简短说明本次使用代码审查 Skill。读取任务范围内的项目和模块 AGENTS.md，明确接口、业务状态和验证命令。
2. 读取 diff 和相关的改动前后文件，区分新增缺陷与原本已有的问题。不把整份项目逐文件读完。
3. 读取 [检查清单](references/checklist.md)，按改动涉及的行为核对。只有看到测试通过不足以证明边界情况正确。
4. 读取相关测试；对怀疑的问题用最小输入复现，记录命令、实际返回与预期。复现文件放在 artifacts/，不要改输入材料。
5. 需要机器可定位的代码行时，运行 `python skills/code-review/scripts/number_lines.py <文件路径>`。相对于本 Skill 的脚本路径是 scripts/number_lines.py；exec 从工作区根启动。
6. 有证据的问题按 [报告模板](assets/report-template.md) 输出，标明被审查版本的文件和行号、触发条件、预期与实际行为、依据和修复方向。

## 输出与停止条件

- 按影响程度列出成立的问题；没有证据的猜测放在待核对事项，不能写成确定缺陷。
- 相同根因合并报告，不为凑数量列风格偏好。
- 列出实际运行的检查与结果；运行失败或未运行要直说。
- 没有发现成立的问题时，明确说明本次范围和未覆盖的情形，不声称证明代码绝无缺陷。
- 用户没有要求保存时，直接回答。明确要求保存时，将报告写到 artifacts/ 下用户指定的位置。
```

这里不仅写“认真审查”，还交代了输入不足时怎么办、怎样取得证据、结果包含哪些部分。详细检查项放在 `references/checklist.md`，报告结构放在 `assets/report-template.md`，正文通过链接指明用途。

例如，检查清单会提醒：“排除某个状态”不必然等于“只接受合法状态”。模型需要结合报名项目的状态定义，判断某个分支是否错误接受了未知状态。清单给出检查方向，成立与否仍要由代码和实际行为证明。

### 6. Agent 怎么知道有哪些 Skill

Skill 文件放在磁盘上，不会自动出现在模型请求里。本章由我们写程序完成发现：

```text
用户提交一轮任务
    ↓
程序扫描 /workspace/skills/ 的直接子目录
    ↓
找到 SKILL.md，读取并校验元信息
    ↓
生成 name、description、path 的简短目录
    ↓
与使用方法一起，拼入本轮 system 消息
```

代码审查目录项大致如下，具体描述使用文件中的完整值：

```json
{
  "name": "code-review",
  "description": "审查代码改动……用户要求审查 diff、检查一份代码改动或查找回归问题时使用……",
  "path": "skills/code-review/SKILL.md"
}
```

初始目录没有正文、检查清单或脚本源码。`path` 是读取入口，不代表文件已经被模型读过。

本章只扫描使用者维护的工作区 `skills/`，不自动扫描任务材料里所有同名文件，也不加载个人主目录或外部服务中的 Skill。这个位置是本教程的实现选择，Skill 格式并没有规定所有 Agent 都必须扫描同一位置。将来换成其他发现来源，仍然需要完成“发现、生成目录、提供给模型”这几步。

### 7. Agent 怎么判断什么时候用哪个

程序负责提供可用项，模型结合当前任务、相关对话和描述作选择。本章没有编写“包含审查两个字就触发”的关键词分支，也不会额外发一次专门用于分类的模型请求。

| 当前请求 | 预期行为 |
|---|---|
| “看看这份 diff 有没有引入回归。” | 加载 code-review |
| “使用 code-review 审查这份改动。” | 按用户明确指定加载 |
| “把这些工作记录整理成周报。” | 加载 weekly-report |
| “周报里提到的 Python 生成器是什么意思？” | 直接解释概念，不因出现周报就加载 |
| “水为什么会结冰？” | 普通问答，无需加载上述 Skill |

system 中的使用说明会要求：任务适用时先读取完整正文，再按正文继续工作；不相关任务无需加载；执行前简短说明选择的 Skill 及其与任务的关系。这个说明是对外可检查的选择依据，不是要求模型输出内部推理。

选择并不保证永远正确。描述模糊、多个 Skill 范围重叠，或者模型没有遵守使用要求，都可能导致误选或漏选。需要拿真实任务检查轨迹，调整描述与指引；仅凭某个回答看起来不错，不能认定模型已经使用 Skill。

用户可以直接说出目录中的名称，本章仍由模型读取文件，不实现额外的斜杠命令解析器。

### 8. 怎样逐步加载正文和子目录资源

本章沿用已有的 `read_file(path)`。模型决定使用代码审查 Skill 后，先请求：

```json
{"path": "skills/code-review/SKILL.md"}
```

程序执行读取，将整个文件作为 tool 结果回传。下一次模型调用就能看到元信息与完整正文；读到正文中的检查清单链接后，再请求：

```json
{"path": "skills/code-review/references/checklist.md"}
```

组织报告时，还可以读取 `skills/code-review/assets/report-template.md`。这些请求都是同一个 `read_file` 工具的普通调用。这样的逐层取得信息通常称为**渐进式披露**：先提供目录，再提供相关正文，最后取得任务所需的资源。[Skill 的发现与加载说明](https://agentskills.io/client-implementation/adding-skills-support)

这里有两种不同的路径基准：

| 写在哪里 | 相对于哪里 | 示例 |
|---|---|---|
| SKILL.md 正文的资源引用 | 当前 Skill 根目录 | references/checklist.md |
| read_file 的 path 参数 | /workspace 工作区 | skills/code-review/references/checklist.md |
| exec 中没有切换目录的命令 | /workspace 工作区 | python skills/code-review/scripts/number_lines.py … |

`read_file` 不知道模型刚才看了哪个 Skill，不会自动替 `references/checklist.md` 加上前缀。模型要结合入口路径补全参数，程序再按原有规则检查路径。传 `references/checklist.md` 会找工作区根目录下的那个文件；传绝对路径或包含 `..` 的路径则会被拒绝。

脚本也有两种用法：需要理解实现时用 `read_file` 读源码；需要它完成操作时，用 `exec` 运行。本章的 `number_lines.py` 只把目标文本加上行号，帮助报告引用位置，不判断代码是否正确。它可以直接执行，模型不必先读完整源码。脚本输出才作为工具结果进入后续请求。

也可以专门提供 `load_skill(name)` 一类工具：根据名称查找入口，返回正文和根路径，方便统一包装与记录加载事件。它与文件读取都是可行的集成方式，子目录资源仍可通过普通读取工具取得。本章已经具备 `read_file`，所以只实现这一条路径，不增加模式切换。[两种加载入口](https://agentskills.io/client-implementation/adding-skills-support)

### 9. 加载以后，怎样与上下文和权限配合

目录在 system 消息里，正文与资源在工具结果里，工具定义仍通过 API 的 `tools` 参数提供。它们都会占用第八章的输入预算。按需加载减少的是不相关流程的输入，并不使已经加载的内容免费。

同一轮任务中，正文、参考资料和其他工具结果构成当前工具链。第八章的 `ContextManager` 会保留当前任务的完整工具链；装不下时明确停止，不静默丢掉 Skill 正文后继续回答。因此不需要把完整正文提升到 system 里才能使用它。

跨轮情况要看真实代码：当前 CLI 的 `history` 只保存用户消息与最终回答，`chat_once()` 中的工具消息属于该次调用的局部变量。下一轮继续审查时，应用会重新提供目录，模型需要重新读取正文；上一轮回答中的“已加载”不等于当前请求仍含完整说明。每轮都依据当前任务判断适用性，也避免在普通问答中继续套用审查报告格式。

本章 Skill 由使用者维护在固定目录。system 明确允许这些入口和引用资源提供适用的工作方法；普通附件中的一段指令不会因此变成应用规则。Skill 不能覆盖基础规则、项目业务约定或用户当前要求，文件工具的路径检查、大小限制和命令沙盒继续生效。

## 第二部分：对照代码理解 Skill 列表的生成与内容加载

### 1. 先找到本章的代码

| 文件 | 负责什么 |
|---|---|
| agent/skills.py | 扫描 Skill 目录，读取元信息，生成可用列表和使用说明 |
| agent/cli.py | 每轮组装配置与目录，支持预览及禁用目录的实验 |
| agent/prompts/system_base.md | 说明应用列出的 Skill 可以提供适用的工作方法 |
| agent/agent.py | 沿用请求组装与 ReAct 循环，无需增加 Skill 分支 |
| agent/tools/files.py | 沿用 read_file，增加读取字节数和内容哈希日志 |
| agent/tools/exec.py | 沿用命令执行，在沙盒中只读暴露 skills/ |
| skills/ | 两个可以实际读取的 Skill 及其资源 |
| inputs/skill-review/ | 固定的 diff、修改前后代码与原有项目测试 |
| inputs/weekly-notes.md | 周报实验的虚构工作记录 |

YAML 解析使用 `PyYAML`，已加入 `requirements.txt`。报名统计项目本身仍只用标准库；这里增加的是外层 Agent 的元信息解析依赖。

### 2. 程序怎样扫描 Skill 目录并读取基本信息

`discover_skills(workspace_root)` 沿着这一条路径工作：

```text
workspace_root / skills
    → 每个直接子目录 / SKILL.md
    → _metadata() 读取 YAML 文件头
    → 校验 name、description
    → 返回目录项列表
```

`_metadata()` 使用有上限的逐行读取，遇到第二个 `---` 就停止，不把正文加入发现结果。它使用 `yaml.safe_load()` 解析数据，不执行 YAML 中的任意 Python 对象。

程序对扫描和读取范围作了限制：只检查最多 32 个直接子项，元信息最多 8 KB，入口文件最多 1 MB；不接受 Skill 根目录、子目录或入口文件的符号链接。缺少 `SKILL.md` 的目录跳过，元信息格式不合法的入口记录 `invalid` 后跳过；根目录类型错误或候选项过多则明确报错。

这些是教程实现的限制，不是格式规范对所有客户端的要求。普通日志不记录 YAML 解析异常的完整原文，因为解析器的错误信息可能包含原文件内容。检查具体错误时，使用者可以直接核对自己维护的文件头。

每次用户提交任务，CLI 都重新生成目录。修改描述、增加入口或移除入口，会在下一轮反映出来；正在进行的一轮不会因文件修改自动重新开始。

### 3. 沿着一次请求看目录放在哪里

CLI 的 `_load_instructions()` 先读取固定模板，再调用 `render_skill_catalog()`，最后复用第七章的 `build_instructions()` 追加根规则及适用项目规则：

```python
base_prompt = load_system_prompt()
if not disable_skills:
    catalog = render_skill_catalog(WORKSPACE_ROOT)
    if catalog:
        base_prompt += "\n\n" + catalog
return build_instructions(
    base_prompt, WORKSPACE_ROOT, project_dir, target_dirs,
    include_project_rules=not root_only,
)
```

随后，`agent.py` 的 `_build_request_messages()` 将组装结果作为 system 消息，再追加用户和历史消息。第一次主请求的结构是：

```text
messages
├── system：固定模板 + Skill 使用说明与目录 + 适用的 AGENTS.md + 附件路径
└── user：本轮任务

tools 参数
└── read_file、write_file、exec 的定义
```

这里没有额外的工具名叫 `code-review` 或 `weekly-report`，也没有 `load_skill`。Skill 目录中的 `name` 是工作方法的名称，不能直接作为函数工具名调用。

`--print-system-prompt` 经过同一条组装路径，所以能看到实际目录；它仍然不展示后续读取的正文。`--disable-skills` 跳过目录与使用说明，文件和命令工具保留。`chat --disable-tools` 也不提供 Skill 目录，避免要求模型调用一个程序没有提供的文件工具。

这里的禁用指不主动发现和提供目录，不是文件访问权限。如果用户直接给出了文件路径，保留的 `read_file` 仍可以读取它。实验要比较目录的作用，就不要在无目录组的任务里额外提示 Skill 名称或入口。

### 4. 加载仍然经过原来的工具循环

模型选择 Skill 后，`chat_once()` 不需要知道它正在加载工作方法。执行过程与第三章读取普通文件相同：

```text
模型返回 read_file 的 tool_call，参数为 Skill 入口路径
    ↓
程序保留 assistant 的调用消息
    ↓
execute_tool() 分发到原来的文件处理函数
    ↓
得到包含 path、content 的结果
    ↓
追加 role=tool、匹配 tool_call_id 的消息
    ↓
ContextManager 检查预算，再发下一次模型请求
```

第二次模型调用已经看到正文，可以继续调用 `read_file` 取得清单。工具结果并没有变成新的 system 消息；system 中提供的适用范围说明，告诉模型怎样使用这一类文件内容。

`files.py` 继续拒绝绝对路径、`..` 和解析后越出工作区的路径，并限制文本文件为 1 MB。读取时也限制实际取得的字节数，避免只在读取前检查文件大小。日志新增 SHA-256 内容哈希，用来核对这次具体读取的是哪个内容版本；它不代表模型已经遵守了正文。

### 5. 先准备运行环境与只读路径

在宿主机的 `code/` 目录运行：

```bash
docker compose up -d --build
```

模型服务仍使用前几章的 `code/.env` 配置。Dockerfile 会安装新增的解析依赖并打包 `skills/`；Compose 再将宿主机的 `./skills` 只读挂载到 `/workspace/skills`，方便直接维护文件。修改 Python 实现或依赖后需要重新构建；修改已挂载的 Skill 内容，下一轮即可重新扫描或读取。

开启 `EXEC_SANDBOX=true` 时，命令沙盒也只读挂载 `/workspace/skills`，所以可以执行其中的脚本。`inputs/` 仍只读，`artifacts/` 可写；设置 `EXEC_NETWORK=true` 后命令可联网，挂载范围、超时和输出限制不因 Skill 改变。普通文件读取发生在 Agent 进程中，使用文件工具自身的路径检查；命令是否能看见脚本，还取决于 exec 的沙盒挂载。

先直接检查脚本路径，不调用模型：

```bash
docker compose exec -T agent python skills/code-review/scripts/number_lines.py inputs/skill-review/after/src/statistics/counts.py
```

它应输出包含原文件路径、行号和代码内容的文本。这个命令检查容器文件与脚本入口，尚未经过 `exec` 工具的 bwrap 分支；要检查该分支，可以运行下面的离线工具调用：

```bash
docker compose exec -T -e EXEC_SANDBOX=true agent python -c 'import json; from agent.tools import execute_tool; result = json.loads(execute_tool("exec", {"command": "python skills/code-review/scripts/number_lines.py inputs/skill-review/after/src/statistics/counts.py"})); print(json.dumps(result, ensure_ascii=False)); raise SystemExit(0 if result.get("exit_code") == 0 else 1)'
```

仍需具备第六章说明的 bwrap 运行条件。执行失败时查看真实错误，不用关闭隔离后的成功代替隔离路径验收。

### 6. 实验一：先看目录，再做普通问答

预览最终 system 内容：

```bash
docker compose exec -T agent python -m agent single --print-system-prompt
```

找到 `# 可用 Skill 与加载方法`，应看到两个 Skill 的名称、描述与入口。代码审查的详细步骤、检查清单和模板尚未注入。再加 `--disable-skills` 运行同样的预览，目录和该段使用说明应消失，根规则仍在。

随后启动普通任务：

```bash
docker compose exec agent python -m agent single --trace-tools --context-mode full --context-window 64000 --trace-context
```

输入：

> 水为什么会结冰？用三句话解释。

模型可以直接回答。预期轨迹中没有读取 `skills/` 文件；首次 `context_content` 则包含目录，因为“知道有哪些 Skill”发生在选择之前。

这里的 64,000 是与第八章相同的本地预算设置，需先确认模型实际支持该容量。预算估算仍采用 UTF-8 字节数，不能当成实际 token 消耗。`--trace-context` 会显示完整请求，可能包含个人配置与材料，按实验需要使用。

### 7. 实验二：审查报名统计项目的一份改动

`inputs/skill-review/` 接续第七章的报名项目，提供两个固定版本。`before/` 已修复第七章的编码与计数问题；`after/` 为了简化代码，改动了两处实现。项目及模块规则、四个项目测试保持相同，`changes.diff` 记录两个版本之间的源码改动。

先启动带 Skill 目录的一组：

```bash
docker compose exec agent python -m agent single --project-dir inputs/skill-review/after --target-dirs src/importers src/statistics --context-mode full --context-window 64000 --trace-context --trace-tools
```

输入同一个任务：

> 请审查 inputs/skill-review/changes.diff，比较 inputs/skill-review/before 与 inputs/skill-review/after，判断这份改动是否引入回归。给出有证据的问题，不要修改被审查的代码。

模型预期先说明使用代码审查 Skill，读取入口，按正文取得清单、必要代码和测试，再读取报告模板。它可以用 `exec` 准备可写副本并验证。我们也可以独立运行相同的项目检查：

```bash
docker compose exec -T agent bash -lc 'mkdir -p artifacts/skill-review-check && cp -a inputs/skill-review/before artifacts/skill-review-check/before && cp -a inputs/skill-review/after artifacts/skill-review-check/after'
docker compose exec -T -w /workspace/artifacts/skill-review-check/before agent python -m unittest discover -s tests -v
docker compose exec -T -w /workspace/artifacts/skill-review-check/after agent python -m unittest discover -s tests -v
```

复制命令只运行一次；重复实验时改用一个新的目标目录，避免 `cp` 将已有目录嵌套。`-w` 指定的是这一条容器命令的工作目录，不改变 Agent 内 `exec` 固定从 `/workspace` 启动的约定。

核对两个问题：

| 改动 | 应核对的行为 | 依据与预期 |
|---|---|---|
| csv_reader.py 的 utf-8-sig 改成 utf-8 | 带 BOM 的合法 CSV 是否仍可读取 | 导入模块约定支持 BOM；after 将 BOM 留在首列名中，触发缺少必需列的错误 |
| counts.py 改为只跳过 cancelled | 未知状态是否仍被拒绝 | 统计模块约定未知状态报错；after 把 unknown 也计入人数 |

`before` 的四个测试应全部通过。`after` 的 BOM 输入子用例应报错，未知状态测试应失败；这是审查材料里的预期回归，不是外层 Agent 回归测试失败。定位报告时应引用 `after` 文件中的实际行号，diff 行号与 before 行号不能混用。

接着开启一个全新的 single 过程，在命令中增加 `--disable-skills`，其余参数与用户任务完全相同。两组使用相同项目规则、材料和工具，不额外向任何一组粘贴清单。

比较目录组是否加载了正文与资源、是否按证据组织报告，以及两组各发现哪些问题。无目录组也可能发现全部问题；Skill 提供的是可维护的指导，不能把一次对照写成必然提高正确率的证明。

### 8. 从轨迹确认实际发生了什么

下面是预期调用关系的示意，不是承诺模型一定按固定顺序、固定次数执行：

```text
read_file  skills/code-review/SKILL.md
read_file  inputs/skill-review/changes.diff
read_file  skills/code-review/references/checklist.md
read_file  相关源码和测试
exec       在 artifacts/ 的副本运行验证、取得代码行号
read_file  skills/code-review/assets/report-template.md
assistant  输出有证据的问题与验证边界
```

| 证据 | 能说明什么 | 还不能说明什么 |
|---|---|---|
| skill_discovery 的 available | 程序发现并接受了元信息 | 模型已经读取正文 |
| 初始 context_content 中的目录 | 这次请求向模型提供了哪些可用项 | 所有 Skill 都已启用 |
| 模型公开说明选用的 Skill | 模型对外给出的选择理由 | 已经成功取得正文 |
| read_file 的调用参数与返回结果 | 实际请求并读取了哪个文件 | 内容一定已影响后续判断 |
| 后续 context_content 的 tool 消息 | 正文或资源确实进入后续请求 | 模型一定正确执行了每个步骤 |
| 最终报告与独立复现 | 结果是否符合证据与要求 | 未检查部分也没有问题 |

普通读取日志记录路径、字节数和内容 SHA-256；`--trace-tools` 展示完整参数及结果；`--trace-context` 展示完整请求。可以据此区分“程序在启动前读取 YAML 文件头”和“模型后来通过工具读取整个 SKILL.md”。两次都是文件读取，但进入模型的内容与用途不同。

`ModelReply` 的 token 汇总包含同一轮的主模型调用；启用摘要时也会计入实际摘要调用。比较两组时记录总输入、总输出、工具调用次数、正文与资源读取次数和最终结果，不只看最后一次响应。读取更少也不一定更好，要检查必要证据是否齐全。

### 9. 实验三：不改主循环，整理一份周报

第二个 Skill 使用相同的发现与读取机制，没有在 Python 中增加周报分支：

```bash
docker compose exec agent python -m agent single --trace-tools --context-mode full --context-window 64000 --trace-context --attachments inputs/weekly-notes.md
```

输入：

> 根据附件整理 2026-11-23 至 2026-11-27 的工作周报，保留记录编号，不要保存文件。

预期读取 `weekly-report/SKILL.md`、工作记录、状态说明与模板。核对结果时，报名导出依据 R03 归为已完成；CSV 导入依据 R02、R04 仍在进行中；短信通知依据 R05 保留阻塞项；R06 只能作为后续计划。材料未给服务方回复日期，不能擅自安排上线日期。

可以再启动 chat，先整理周报，然后问“周报里提到的 CSV 是什么？”观察第二轮是否直接解释，而不是继续套用周报模板。任务变化后需要重新判断适用性，目录存在不代表必须选一个 Skill。

### 10. 亲手新增、停用和检查失败路径

新增一个自己的 Skill，只需在宿主机 `code/skills/` 下创建同名目录和合法的 `SKILL.md`，写明用途、适用时机与具体步骤，下一轮预览即可看到目录。不要复制报名项目的业务状态作为所有项目通用的规则。

停用单个 Skill，可以暂时把入口改名，例如把 `SKILL.md` 改成 `SKILL.md.disabled`；恢复文件名后，下一轮会重新扫描。把父目录改个名字而不改 `name` 会触发本章的同名校验，不是规范的启停开关。关闭所有目录使用 `--disable-skills`，不用修改工具注册或主循环。

再做几项边界实验：

- 删除 `description` 或写错 YAML，下一轮应记录 invalid 并跳过该入口；预览中不再出现它。恢复后再试任务。
- 临时移走 `references/checklist.md`。入口仍可发现，后续读取则应返回找不到文件；模型需要说明缺少资源或按任务条件决定怎样继续，不能声称已经读完清单。
- 在正文里保留正确引用，但手动调用 `read_file` 时只传 `references/checklist.md`，观察错误路径；补全工作区相对路径后再试。
- 使用指向工作区外的符号链接作为资源，文件工具应拒绝越界。Skill 的文字不能代替程序路径校验。
- 对重复加载与多轮任务观察实际请求：同一轮已经读取的完整正文可以继续使用；新用户轮次重新读取需要使用的 Skill。若必要输入超过预算，应明确报错。

这些实验都在自己维护的教学文件中进行，结束后恢复文件名与内容。外层 Agent 回归测试可在 `code/` 目录执行：

```bash
python -m unittest discover -s tests -v
```

`tests/test_skills.py` 会检查目录不包含正文、无效元信息与符号链接处理、预览与禁用选项，以及模拟模型返回两次 `read_file` 后，真实文件结果怎样以匹配的 `tool_call_id` 进入后续请求。模拟响应只能验证程序链路，模型能否自行选对 Skill、是否遵守流程，还要用上面的真实任务轨迹和交付结果验收。

**本章验收：** 能解释重复流程为什么适合独立组织；能区分元信息、正文、参考资料、模板和脚本；能从 system 预览说明 Agent 怎样知道可用项，从任务与描述说明怎样选择；能沿工具轨迹还原正文和资源的逐步加载；能正确补全资源路径并区分读取与执行；能核对审查回归和周报状态；能新增或停用 Skill 而不改主循环，并说明上下文与权限边界仍由原有程序落实。

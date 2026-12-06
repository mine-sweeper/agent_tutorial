# 自己动手做一个 Agent

这是一个面向有 Vibe Coding 基础读者的实践教程。从一次 LLM 请求开始，亲手逐步实现一个能读取材料、使用工具、管理状态、分派工作，并按目标持续执行和检查结果的 Agent。AI 编码工具可以作为个人辅助方式。

全课共 19 章，示例代码放在 `code/` 中，随章节逐步扩展。第 1–18 章先介绍概念，再对照代码分析，并配有实现或运行实验；第 19 章用整体流程、代码地图和已有轨迹回顾全课。

## 教程目录

每章对应一个 Git 分支，保存该章的示例代码与正文。下面的章节链接直接指向对应分支，阅读和运行时请使用同一分支。

### 第一部分：从 LLM 到 Agent（第 1–4 章）

从请求与响应开始，加入稳定规则、文件工具和 ReAct 循环，让模型能够根据实际执行结果继续行动。

1. [一次 LLM 请求里有什么？](https://github.com/mine-sweeper/agent_tutorial/blob/chapter1/tutorial/01-llm-request-response.md)（`chapter1`）
2. [给助手写一份工作守则](https://github.com/mine-sweeper/agent_tutorial/blob/chapter2/tutorial/02-system-prompt.md)（`chapter2`）
3. [附件与交付物——从聊天操作看到文件工具](https://github.com/mine-sweeper/agent_tutorial/blob/chapter3/tutorial/03-attachments-and-artifacts.md)（`chapter3`）
4. [ReAct](https://github.com/mine-sweeper/agent_tutorial/blob/chapter4/tutorial/04-tools-and-react.md)（`chapter4`）

### 第二部分：构建完整的 Agent Harness（第 5–13 章）

逐步加入运行控制、沙盒、项目规则、Context、Skill、Session、Memory、Sub-agent 和图像理解，支撑复杂任务。

5. [Harness——让 Agent 能承担复杂任务](https://github.com/mine-sweeper/agent_tutorial/blob/chapter5/tutorial/05-harness.md)（`chapter5`）
6. [工具运行隔离——把高风险命令放进沙盒](https://github.com/mine-sweeper/agent_tutorial/blob/chapter6/tutorial/06-tool-isolation.md)（`chapter6`）
7. [AGENTS.md——让通用 Agent 理解用户与项目](https://github.com/mine-sweeper/agent_tutorial/blob/chapter7/tutorial/07-project-instructions.md)（`chapter7`）
8. [Context——上下文变长后，如何保留真正有用的部分](https://github.com/mine-sweeper/agent_tutorial/blob/chapter8/tutorial/08-context.md)（`chapter8`）
9. [Skill——把重复流程做成按需加载的能力包](https://github.com/mine-sweeper/agent_tutorial/blob/chapter9/tutorial/09-skills.md)（`chapter9`）
10. [Session 隔离——让每件任务有自己的状态和文件](https://github.com/mine-sweeper/agent_tutorial/blob/chaptera/tutorial/10-session-isolation.md)（`chaptera`）
11. [Memory——记住有用的事实，也允许纠错和遗忘](https://github.com/mine-sweeper/agent_tutorial/blob/chapterb/tutorial/11-memory.md)（`chapterb`）
12. [Sub-agent——把边界清楚的任务交给另一个 Agent](https://github.com/mine-sweeper/agent_tutorial/blob/chapterc/tutorial/12-subagents.md)（`chapterc`）
13. [多模态入门——让 Agent 看懂图片](https://github.com/mine-sweeper/agent_tutorial/blob/chapterd/tutorial/13-image-understanding.md)（`chapterd`）

### 第三部分：进阶话题（第 14–18 章）

用 Goal 持续推进目标，以 Harbor 评估表现，分析 Token 消耗，扩展 Browser Use，并从任务经历中积累经验，展示自动进化的能力。

14. [Goal 模式——真正完成任务后再交付](https://github.com/mine-sweeper/agent_tutorial/blob/chaptere/tutorial/14-goal-mode.md)（`chaptere`）
15. [Harbor 评测——知道 Agent 能把任务完成到什么程度](https://github.com/mine-sweeper/agent_tutorial/blob/chapterf/tutorial/15-harbor-evaluation.md)（`chapterf`）
16. [节省 Token——从逐条请求找到浪费](https://github.com/mine-sweeper/agent_tutorial/blob/chapterg/tutorial/16-performance-and-tokens.md)（`chapterg`）
17. [Browser Use——让 Agent 操作有状态的网页](https://github.com/mine-sweeper/agent_tutorial/blob/chapterh/tutorial/17-browser-use.md)（`chapterh`）
18. [从 Trajectory 总结可复用经验](https://github.com/mine-sweeper/agent_tutorial/blob/chapteri/tutorial/18-trajectory-learning.md)（`chapteri`）

### 全课总结

19. [总结——看懂 Agent 的整体结构](https://github.com/mine-sweeper/agent_tutorial/blob/chapterj/tutorial/19-agent-overview.md)（`chapterj`）

## 目录结构与章节版本

```text
agent_tutorial/
├── README.md
├── tutorial/                    # 第 1–19 章正文
└── code/                        # 持续演进的教程代码
    ├── AGENTS.md                # 通用 Agent 与用户约定
    ├── agent/                   # 入口、模型调用、工具、状态与运行控制
    ├── skills/                  # 按需读取的工作方法、资源和脚本
    ├── inputs/                  # 各章实验材料
    │   ├── registration/        # 第 7 章报名统计项目
    │   ├── weekend-trip/        # 第 8、16 章文档检索与用量对照
    │   ├── skill-review/        # 第 9 章审查材料
    │   ├── session-demo/        # 第 10 章两项活动的记录
    │   ├── iphone-research/     # 第 12 章产品调研材料
    │   ├── image-demo/          # 第 13 章餐桌图片
    │   ├── goal-demo/           # 第 14 章离线升级任务
    │   ├── token-demo/          # 第 16 章简单问题与路由材料
    │   ├── browser-demo/        # 第 17 章网页查询任务
    │   └── trajectory-demo/     # 第 18 章论文检索与纠正材料
    ├── sessions/               # 各会话的 inputs、artifacts、tmp（运行时生成）
    ├── .session-state/         # 会话状态、锁、运行记录与 Goal 状态（运行时生成）
    ├── memory/                 # Memory JSON 文件（运行时生成）
    ├── tests/                  # Agent 回归测试
    ├── evals/harbor/            # 宿主机评测适配器、任务与 verifier
    ├── requirements.txt        # 日常 Agent 环境依赖
    ├── .env.example            # 模型与运行配置模板
    └── docker-compose.yml      # 本地运行环境
```

`code/` 保存随章节逐步扩展的示例代码，不同章节的代码版本由 Git 分支区分。第 1–9 章对应 `chapter1`–`chapter9`，第 10–18 章依次对应 `chaptera`–`chapteri`，第 19 章为 `chapterj`。阅读某章时切换到对应分支，按该分支正文运行；后面的分支累积了此前的能力。

## 运行环境与入口

代码使用 **Python 3.12**，通过 Docker Compose 运行。主模型采用 OpenAI Python SDK 的 Chat Completions API；配置 `OPENAI_MODEL`、`OPENAI_API_KEY`，使用兼容服务时再填写 `OPENAI_BASE_URL`。

在 `code/` 目录准备配置并启动：

```bash
cp .env.example .env
# 编辑 .env，填写模型配置
docker compose up -d --build
docker compose exec agent python -m agent single
```

第一章介绍环境准备和最小请求。后续章节使用的主要入口如下；参数的完整组合、材料路径与实验步骤见对应正文。

| 用途 | 入口或选项 | 章节 |
|---|---|---|
| 单轮任务、多轮对话 | `python -m agent single`、`python -m agent chat` | 1–4 |
| 提供文件、观察工具动作 | `--attachments 路径1 路径2`、`--trace-tools` | 3–4 |
| 项目规则与提示词预览 | `--project-dir`、`--target-dirs`、`--root-only`、`--print-system-prompt` | 7 |
| 上下文预算与历史整理 | `--context-mode full\|recent\|summary`、`--keep-turns`、`--trace-context` | 8 |
| Skill 对照 | `--disable-skills` | 9 |
| 恢复、归档与取消归档 | `--resume UUID`、`python -m agent session archive UUID`、`session unarchive UUID` | 10 |
| Memory 归属 | `--memory-user`、`--memory-project` | 11 |
| 子任务与网页工具 | `--disable-subagents`、`--subagent-workers`、`--web-mode snapshot\|online` | 12 |
| 自主推进目标 | `python -m agent goal` | 14 |
| 批量评测入口 | `python -m agent.batch` | 15 |
| 用量分析、路由与对照 | `python -m agent.profile`、`single/chat --route`、`python -m agent.compare_usage` | 16 |
| 浏览器工具 | `--browser-mode demo\|online`、`--browser-hosts` | 17 |
| 记录经历、生成候选 Skill | `single/chat --record-trajectory`、`python -m agent learn --session UUID --name 名称` | 18 |

新 Session 的 UUID 由 Harness 创建并显示，`--resume UUID` 只恢复已有会话。附件副本和交付物保存在 `sessions/<UUID>/`；`write_file` 只能写当前会话的 `artifacts/`。公共 Skill 通过 `skills/...` 读取，模型需要时用 `read_file` 加载正文，脚本通过 `exec` 运行。

`--disable-tools` 用于不提供内置工具的对照模式，同时不注入 Skill 目录。普通主工具循环默认最多 8 轮，`--max-tool-rounds` 可设为 1–100。Goal 另有累计阶段、请求和工具预算，并在首次计划确认后自动推进 Exec、Verify 与必要的调整；批准标准改变时重新确认。

### 按章节开启额外能力

当前命令沙盒默认 `EXEC_SANDBOX=true`、`EXEC_NETWORK=false`、`EXEC_TIMEOUT_SECONDS=30`，不额外传入环境变量。已有 `.env` 的显式配置会覆盖默认值；修改后需要更新容器。`EXEC_SANDBOX=false` 关闭命令沙盒，此时仅靠会话工作目录不能限制命令访问其他路径。

| 能力 | 配置与范围 |
|---|---|
| 在线搜索（第 12 章） | `--web-mode online` 的 `web_search` 需要 `BRAVE_SEARCH_API_KEY`；按已知 URL 使用 `web_read` 不需要搜索密钥。`snapshot` 只访问固定材料。网页工具与命令网络开关分别控制。 |
| 命令联网（第 12、13、18 章相关实验） | 通过 `exec` 请求网络时显式设置 `EXEC_NETWORK=true`，保留文件范围限制。 |
| 独立 VLM（第 13 章） | 配置 `VLM_BASE_URL`、`VLM_API_KEY`、`VLM_MODEL`，并设置 `EXEC_NETWORK=true`、`EXEC_ENV_ALLOWLIST=VLM_BASE_URL,VLM_API_KEY,VLM_MODEL`、`EXEC_TIMEOUT_SECONDS=90`。视觉用量由脚本另行保存。 |
| Goal（第 14 章） | 要求 `EXEC_SANDBOX=true`；Verify 的命令工作区只读，验收需有本次运行中成功、完整的证据。 |
| Harbor（第 15 章） | Harbor 0.27.0 使用宿主机独立 Python 3.12 环境，通过宿主机 Docker 创建 trial 容器。正式评分需独立裁判配置；演示成绩反映固定材料条件下的表现。详见[评测说明](code/evals/harbor/README.md)。 |
| 路由（第 16 章） | 配置 `ROUTER_MODEL` 并显式使用 `--route`。`--router-thinking off` 和简单回答分支使用 Qwen 思考开关扩展，需要兼容服务支持。 |
| Browser Use（第 17 章） | 默认关闭。`demo` 使用本地虚构文档站，`online` 通过 `--browser-hosts` 限制公开站点；每轮结束释放页面。当前实现遇到超出阅读范围的动作会停止并要求用户接管。 |
| 自动进化（第 18 章） | 从任务轨迹与用户反馈中总结可复用经验，逐步改进后续工作方法。经验以候选 Skill 等外部内容承载，需要检查实际效果。论文练习使用联网 `exec`，无需 Brave Key。 |

### 运行记录与回归检查

`.session-state/<UUID>/requests.jsonl` 默认记录请求元数据、输入输出 Token 用量、缓存量、耗时与状态，不保存完整消息正文；`--trace-context` 会额外保存实际请求内容。缺失用量保持未知。`--record-trajectory` 则记录用户消息、工具参数与结果、最终答复及回合状态，供第十八章总结经历使用。

在安装了 `code/requirements.txt` 依赖的 Python 3.12 环境中，或在构建容器后运行回归测试，无需外部模型服务：

```bash
# code/ 目录，本地依赖环境
python -m unittest discover -s tests -v

# 或在已启动的容器中
docker compose exec -T agent python -m unittest discover -s tests -v
```

`inputs/registration/` 保留了第七章使用的两处缺陷，初始项目测试失败是实验的一部分，修改应在 `artifacts/` 的副本中进行。`inputs/skill-review/` 单独保存修复后的 before 与待审查的 after，after 中的两处回归用于第九章实验。

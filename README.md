# 自己动手做一个 Agent

这是一个面向有 Vibe Coding 基础读者的实践教程项目。读者从一次简单的 LLM 请求开始，亲手逐步实现一个自己能用的 Agent。教程不依赖特定 coding agent；AI 编码工具可以作为个人辅助方式。

教程围绕同一个项目持续迭代，内容计划涵盖模型请求与返回、system prompt、附件与工具、工具运行环境、Harness、沙盒隔离、AGENTS.md、上下文管理、Skill、图像理解、Session 隔离、Memory、Sub-agent、Goal、使用 Harbor 评估自定义 Agent、可靠性与成本优化，以及 IM 远程使用。每章先介绍组件概念，再对照代码分析，并配有可运行代码或实验。

## 目录结构

```text
agent_tutorial/
├── README.md
├── agent-course-design.md       # 教程大纲与设计方案
├── agent-harness-tutorials.md   # Agent Harness 教程调研
├── tutorial/                    # 教程正文
│   ├── 01-llm-request-response.md
│   ├── 02-system-prompt.md
│   └── ...
└── code/                        # 持续演进的教程代码项目
    ├── AGENTS.md                # 通用 Agent 与用户配置
    ├── agent/                   # Agent 实现代码
    ├── skills/                  # 第九章按需读取的工作方法与资源
    ├── inputs/registration/     # 第七章报名统计实验的原始项目
    ├── inputs/weekend-trip/     # 第八章三份长文档与检索实验
    ├── inputs/skill-review/     # 第九章固定的改动前后版本与 diff
    ├── tests/                   # Agent 的回归测试
    └── docker-compose.yml       # 本地运行环境
```

教程正文统一放在 `tutorial/` 下。`code/agent/` 存放 Agent 实现，`code/docker-compose.yml` 管理本地运行环境。`code/` 是一个持续演进的代码项目，不按章节拆分目录；读者通过 Git 分支切换到对应章节的代码状态，与教程内容对照学习。

第一至第九章正文已编写。当前代码包括模型请求、固定 system prompt、文件与命令工具、ReAct 循环、沙盒运行示例、AGENTS.md 的分级加载，上下文预算、历史裁剪与滚动任务笔记，以及通过 read_file 按需加载 Skill。章节对应的代码状态通过 Git 分支切换。

## 运行环境

教程代码计划使用 **Python 3.12**。

代码使用 Python 3.12，并通过 Docker Compose 运行。第一章使用 OpenAI Python SDK 的 Chat Completions API；模型名、API Key 和可选的兼容服务地址通过 `code/.env` 配置。具体步骤见 [第一章](tutorial/01-llm-request-response.md)。

第七章中，`python -m agent single` 和 `python -m agent chat` 默认加载工作区根 AGENTS.md。通过 `--project-dir` 指定项目，`--target-dirs` 指定项目内的任务目录；`--root-only` 用于比较只自动注入通用规则的效果。各层都使用 AGENTS.md，由所在目录决定作用范围。`python -m agent.work` 是复用 single 的实验快捷入口。完整实验见 [第七章](tutorial/07-project-instructions.md)。

给上述入口添加 `--print-system-prompt`，可以完整查看当前配置拼接后的 system prompt，并直接退出，不读取任务输入或调用模型。输出可以重定向到文件，用于比较根规则、项目规则和模块规则分别加入了哪些内容。

第八章只使用根 AGENTS.md。通过 `--context-mode full|recent|summary` 显式启用上下文预算，`--keep-turns` 控制保留的完整历史轮数，`--trace-context` 查看完整请求与摘要输入。全文读取、按需检索和多轮历史整理都使用现有的 single、chat 入口。完整步骤和估算边界见 [第八章](tutorial/08-context.md)。

第九章默认发现 `code/skills/*/SKILL.md`，把名称、描述和工作区相对路径加入 system 消息。模型通过已有的 `read_file` 读取正文与引用资源，运行脚本仍使用 `exec`。`--disable-skills` 用于不注入目录的对照实验；`--disable-tools` 同时不提供 Skill 目录。`--print-system-prompt` 查看目录，`--trace-tools` 与 `--trace-context` 查看实际加载过程。Skill 结构、资源路径与两组任务实验见 [第九章](tutorial/09-skills.md)。

Agent 回归测试可以在 `code/` 目录执行 `python -m unittest discover -s tests -v`，不需要模型服务。`inputs/registration/` 中保留了用于实验的两处缺陷，其项目测试初始失败是预期行为；修复应在 `artifacts/` 的副本中进行。`inputs/skill-review/` 另行保存修复后的 before 与待审查的 after；after 的两处回归是第九章审查实验的预期输入。

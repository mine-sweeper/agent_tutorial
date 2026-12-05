# 第 15 章：Harbor 评测——知道 Agent 能把任务完成到什么程度

前面已经实现了工具调用、上下文管理、Skill、Session、Memory、Sub-agent 和图像理解，第十四章又用 Goal 组织规划、执行和验收。现在的 Agent 能接受目标，自行选择工具，也能检查结果并继续修正。

但运行过几个例子，还不能说明它面对不同任务时能做到什么程度。同一道题换一次运行，结果是否稳定？修改提示词、增加工具或使用 Goal 后，效果是否提高？任务完成了多少，花了多少时间和 Token？

本章解决的问题是：**用固定任务、明确标准和完整运行记录，系统地评测自己写的 Agent。** 我们使用 Harbor 组织执行，用 WideSearch 的一道现成任务演示接入与评分，再学习怎样重复运行和分析结果。

## 第一部分：先认识 Agent 评测与 Harbor

### 1. Goal 会验收，为什么还要评测

Goal 中的 Verify 服务于当前任务：检查实际产物，把缺口交回 Exec，决定是否继续推进。这是 Agent 工作流程的一部分，影响它怎样完成任务。

评测关心的是整个系统表现如何。任务作者事先确定题目、输入、运行限制和评分规则，Agent 提交后，再按相同规则衡量结果。普通 ReAct、Goal 或其他实现，都可以成为被评测对象。

两者可以同时存在：Agent 在内部反复检查，外部评测仍然按事先固定的标准评分。增加 Verify 是否有效，也需要在同一批任务上比较，而不能只凭一次自报通过判断。

一次完整评测至少要固定这些条件：

| 条件 | 为什么需要记录 |
|---|---|
| 任务和标准答案版本 | 题目或答案变了，分数就不能直接比较 |
| Agent 代码、提示词和配置 | 说明测的是哪个系统 |
| 模型、接口及生成参数 | 模型与服务配置会影响结果 |
| 工具、网络范围和运行环境 | 能使用的能力不同，完成条件也不同 |
| 时间、调用次数和上下文预算 | 更多资源可能换来更高完成度 |
| 重复次数及全部尝试 | 观察稳定性，避免只留下最好的一次 |

可复现意味着运行步骤、输入和配置能够重建，并不保证在线网页或模型每次给出完全相同的结果。联网任务还要记录访问时间与来源；固定本地材料的评测则衡量另一组条件，结果应分开报告。

### 2. 评测可以怎样做

评测的核心是准备任务、运行 Agent，再按明确标准检查结果。实现这套流程有多种方式。只有几道题时，可以直接运行 Agent，逐项人工核对答案和交付物；需要反复比较版本时，也可以自己写脚本，批量提交题目、保存结果、调用评分函数并汇总指标。

任务和 Agent 多起来后，执行工作本身也会变复杂：不同任务需要不同依赖，每次尝试要有干净的环境，某个 Agent 可能超时退出，还要安排并发、收集文件和保存失败信息。这些工作可以自己实现，也可以交给现成的评测框架。

因此，**系统评测不要求必须使用 Harbor。** 要根据任务特点、执行环境和评测规模选择工具。本章使用 Harbor，是为了复用已有的任务格式、环境管理和批量运行能力，集中学习怎样把自己的 Agent 接进去，以及怎样解释评测结果。

### 3. Harbor 是什么，为什么选它

[Harbor](https://github.com/harbor-framework/harbor) 是由 Terminal-Bench 团队开发的开源 Agent 评测与运行框架，是业界常见的 Agent 评测方案之一，也被用作 Terminal-Bench 2.0 的官方运行框架。它提供命令行和 Python 接口，可以接入 Claude Code、Codex、OpenHands 等已有 Agent，也允许接入自己编写的 Agent。

实际使用时，我们告诉 Harbor：运行哪些任务、使用哪个 Agent 和模型、每道题尝试几次、允许多少并发，以及使用什么运行环境。Harbor 按这些配置组织执行，为任务准备环境，启动 Agent，运行评分程序，收集结果。执行环境可以使用本地 Docker，也可以接到受支持的云端沙盒。

本章选择它，主要因为它把几件常见工作组织好了：任务说明、环境和验收程序有统一的打包约定；不同 Agent 可以通过适配器接入；同一批任务可以重复或并发运行；每次尝试的日志、交付物、异常和评分结果有明确的保存位置。这些能力方便我们从一条演示题逐步扩展到一批任务。

这里有三层职责：我们写的 **Agent** 负责完成任务；**WideSearch 这样的基准**提供题目、参考答案和评分规则；**Harbor** 负责把任务、Agent、运行环境和评分程序组织起来。接入 Harbor 后，仍然需要选择合适的题目，并检查评分标准能否反映自己的需求。

### 4. Harbor 怎样组织一次评测

可以把一次评测理解为：出题、准备考场、让 Agent 作答、收卷，再按规则评分。Harbor 用下面这些概念描述这套流程，具体定义也可以查阅[官方核心概念文档](https://docs.harborframework.com/core-concepts)。

| Harbor 概念 | 在本章里是什么 |
|---|---|
| Task | WideSearch 原题、运行环境与评分入口组成的题包 |
| Dataset | 一组任务，例如从 WideSearch 中选出的若干道题 |
| Environment | Agent 执行任务的容器，以及独立的评分容器 |
| Agent adapter | 将 Harbor 的任务交给教程 Agent 的适配器 |
| Verifier | 读取答卷、调用评分逻辑并写出 reward 的程序 |
| Trial | 某个 Agent 对某道题的一次尝试 |
| Job | 一批 trial，可以包含多道题、多个配置和重复尝试 |

我们已有的 Agent 仍然负责模型请求、工具选择、上下文和 Session；Harbor 负责启动它、限制执行时间、调用 verifier、收集日志并汇总运行结果。

例如，同一道题让两个 Agent 版本各尝试三次，就会产生六个 trial。每个 trial 分别准备运行环境、执行任务并评分，这六次尝试可以放在同一个 job 中。这样既能比较版本，也能观察同一版本多次运行的稳定性。

一个有用的评分结果，应当能沿着记录解释：哪项要求没完成、哪个字段不正确、是否发生异常，以及耗时和用量是多少。只有一个总分，很难知道下一步该改什么。

### 5. 本章用哪道现成题

本章使用 [WideSearch](https://github.com/ByteDance-Seed/WideSearch) 的中文题 `ws_zh_033`。任务要求查询 2024 年 Steam 年度最畅销游戏铂金榜中的游戏及发行公司，再查这些公司发行的哪些游戏获得了 2014—2024 年 TGA 最佳动作游戏或最佳动作／冒险游戏奖；提名不计入，没有获奖游戏时填“无”。

答卷是一张中文 Markdown 表格，依次包含三列：

```text
2024年steam年度最畅销游戏 | 发行公司 | 获奖游戏
```

这道题的标准答案有 12 行。它的规模相对小，但仍需要建立榜单范围、辨认发行公司、关联历年获奖信息，再把结果整理成指定表格。这里保留原题要求，不根据某次输出缩减题目。

题目、标准答案和评分配置来自 [WideSearch 官方数据集](https://huggingface.co/datasets/ByteDance-Seed/WideSearch)。题包的 `provenance.json` 记录数据 revision、评分源码提交和文件 SHA-256。标准答案只用于验收，不作为 Agent 的输入。

本章沿用第十二章的 `snapshot` 模式：`web_search` 在本地材料中按关键词检索，`web_read` 按 URL 读取固定摘记，不访问搜索服务，也不需要 Brave API key。题包中的 `environment/sources.json` 包含榜单、商店发行商信息及历年奖项记录，逐条保留来源 URL 和获取日期；它是为教学整理的材料，不是 WideSearch 官方语料，也不是原网页全文。榜单、发行商与获奖记录分别提供，仍由 Agent 完成关联。

因此，这次测的是固定材料条件下的检索、核对与表格交付能力。它不能衡量开放网络上的资料发现能力，分数不能直接与 WideSearch 的在线评测成绩比较。

### 6. “完成到什么程度”怎样衡量

WideSearch 同时考察结果的正确性和完整性。只找到一部分且全部正确，与列出很多但掺入错误，不能当成相同表现。

| 指标 | 本章怎样理解 |
|---|---|
| Row precision | 提交的条目中，有多少整行正确 |
| Row recall | 标准答案中的条目，有多少被完整找出 |
| Row F1 | 综合整行正确性和覆盖程度 |
| Item precision / recall / F1 | 将检查细化到单元格 |
| Score | 整张表是否完全满足评分条件，取 0 或 1 |

例如标准答案有 12 行，提交的 11 行全部正确，那么 row precision 是 1，row recall 是 11/12，row F1 约为 0.957，整表 score 仍是 0。这是指标含义的计算示例，不是一次真实模型成绩。

本题三个字段的原始配置都使用语义判断。游戏可能有中英文名称，发行公司的写法也可能不同，不能简单把字符串不同全部判错。评分器先对齐列名和条目标识，再依据原题的字段规则判分。对齐后的主键列按匹配计分，其余列按原配置检查。

Harbor 的 verifier 可以输出一个数，也可以输出包含多个指标的 `reward.json`。本章以 row F1 作为 `reward`，同时保留整表 score、行与单元格指标。分析时必须写清指标名称，不能把 F1=0.8 说成“80% 的任务全部通过”。

### 7. 评分器也需要检查

标准答案可能有问题，表格解析可能失败，模型裁判也可能误判。同义表达、空值、“无”和未知信息，都需要结合原题规则理解。评分器能检查哪些条件，决定分数能支持怎样的结论。

本章保留官方评分公式和裁判 prompt，将模型连接替换为 OpenAI-compatible API，并增加明确的异常检查。裁判超时、缺少配置或返回不完整 JSON 时，不写正式 reward。它们属于评测故障，不能悄悄当成 Agent 得了零分。

为离线检查，另提供 `exact-diagnostic` 模式：只对完全相同的字段给分，不调用裁判，也不产生 Harbor reward。这个模式可以验证删行或改错字段是否影响指标，但不能代替本题的语义评测。

还要记住：本题评分主要比较最终表格和标准答案。一个字段得分正确，并不自动证明它的网页来源可靠；来源核验仍需要查看实际工具轨迹。单题演示用于学会流程，判断整体能力需要扩展任务覆盖面并重复运行。

## 第二部分：对照代码接入与运行

### 1. 先分清宿主机与容器

本章固定 **Harbor 0.27.0、Python 3.12**。Harbor 装在宿主机的独立 Python 环境中，调用宿主机 Docker。前面通过 `docker compose up` 启动的日常使用容器不参与这次评测。

```mermaid
flowchart TD
    H[宿主机 Harbor 与适配器] --> A[为 trial 新建任务容器]
    A --> R[教程 Agent：模型、工具、Session]
    R --> O[原始答复、轨迹与用量]
    H --> V[独立 verifier 容器]
    O --> V
    V --> S[字段评分与 reward]
    H --> J[宿主机 job 结果目录]
    S --> J
```

任务容器只运行 Agent 及其工具，不需要 Docker daemon 或宿主机 Docker socket。第六章的 bwrap 仍负责命令工具的 Session 范围；Harbor 容器负责一次 trial 的运行环境和生命周期。

新增代码按职责放在共享项目里：

| 文件 | 作用 |
|---|---|
| [agent/batch.py](../code/agent/batch.py) | 非交互输入、原样提交最终回答、逐次保存轨迹与用量 |
| [evals/harbor/adapter.py](../code/evals/harbor/adapter.py) | 宿主机加载的 Harbor 自定义 Agent |
| [build-runtime.sh](../code/evals/harbor/build-runtime.sh) | 构建仅包含运行文件的评测镜像 |
| [configs/widesearch.json](../code/evals/harbor/configs/widesearch.json) | 任务、Agent 参数、并发与重复次数 |
| [tasks/ws_zh_033/](../code/evals/harbor/tasks/ws_zh_033/) | 原题、环境、标准答案及评分代码 |
| [summarize.py](../code/evals/harbor/summarize.py) | 从 trial 结果提取分数、异常和已知用量 |

### 2. 在宿主机准备 Harbor

以下命令均从宿主机的 `code/` 目录执行；在仓库根目录时先执行 `cd code`。Harbor 可以安装在宿主机的 `agent_tutorial` Conda 环境，也可以使用独立虚拟环境。已经安装好时，激活对应环境即可；下面给出另建虚拟环境的安装方式：

```bash
uv venv --python 3.12 .venv-harbor
source .venv-harbor/bin/activate
uv pip install -r evals/harbor/requirements.txt
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
harbor --version
harbor run --help
docker version
docker compose version
```

这里的版本输出应为 0.27.0。Docker 需要同时具有可用的 daemon 和 Compose 插件。若不能连接 daemon，先解决宿主机环境问题，此时还没有执行 Agent 或评分器。

`evals/` 位于 `code/` 中。上面的 `PYTHONPATH` 把这个目录加入宿主机 Python 的模块搜索路径；普通 `harbor` 命令不会自动将教程目录加入搜索路径。若在新终端中遇到 `No module named 'evals'`，先回到 `code/` 并重新设置 `PYTHONPATH`。

再构建评测镜像：

```bash
bash evals/harbor/build-runtime.sh
docker image inspect agent-tutorial-eval:ch15 --format '{{.Id}}'
```

构建脚本复用现有 Dockerfile，复制 `agent/`、`skills/`、固定运行依赖及一份通用评测规则。它不会把宿主机的 `.env`、历史 Session、Memory、题包或标准答案带进构建上下文。镜像中的 `agent-version.txt` 是这些构建输入的内容摘要，适配器会读取它作为 Agent 版本记录；镜像 ID 也应随实验保存。

`agent-tutorial-eval:ch15` 是本地标签，重新构建会更新它。配置启用 `force_build`，使 Harbor 重新构建任务环境，避免比较两个版本时沿用旧任务镜像。记录源码版本、内容摘要和镜像 ID，才能说明每批试验测的是什么。

### 3. 看懂一个 Task 的文件

```text
ws_zh_033/
├── instruction.md           # 给 Agent 的原始任务
├── task.toml                # 时间、资源、产物及 verifier 配置
├── provenance.json          # 数据与评分源码版本
├── environment/
│   ├── Dockerfile           # FROM 教程评测运行镜像
│   └── sources.json         # 固定网页摘记，供 snapshot 模式读取
└── tests/
    ├── Dockerfile           # 独立 verifier 的依赖和文件
    ├── test.sh              # Harbor 的验收入口
    ├── grade.py             # 评分与 reward 转换
    ├── gold.csv             # 标准答案
    ├── evaluation.json      # 原题的列、主键及评分规则
    └── vendor/              # 固定提交的官方评分实现和许可证
```

任务镜像通过 `COPY sources.json /workspace/inputs/web-snapshot.json` 放入固定材料；基础运行镜像仍不包含题目或答案。

`instruction.md` 是作答要求，`environment/` 准备作答环境，`tests/` 准备验收。它们的消费方不同，不应为了方便把整个题包复制进 Agent 镜像。

本章的 `task.toml` 有几个关键字段：

```toml
version = "1.0"
artifacts = ["/logs/agent/batch/answer.md"]

[agent]
timeout_sec = 1200

[environment]
cpus = 2
memory_mb = 2048
build_timeout_sec = 1200

[verifier]
timeout_sec = 600
environment_mode = "separate"
```

`artifacts` 是顶层字段，写在分节之前。它指定需要收集并送入独立验收环境的答卷路径。verifier 中的答卷仍位于这个源路径；不要将宿主机保存产物的位置误当成 verifier 内部路径。

`agent.timeout_sec` 限制整个 Agent 尝试，工具本身还有单次命令超时和轮数限制；`verifier.timeout_sec` 则限制评分阶段。独立验收时，Agent 的整个文件系统不会自动进入 verifier，只有声明的产物等指定内容会传过去。

`tests/Dockerfile` 把评分文件烘焙进独立镜像，`tests/test.sh` 只负责启动 `grade.py`。这种方式使用的字段和文件上传时机，以锁定版本的 [独立 verifier 文档](https://docs.harborframework.com/tasks/separate-verifier)及实际实现为准。

### 4. 怎样给现有 Agent 增加评测入口

之前的 CLI 用 `input()` 接受任务，终端里同时显示提示、回答和用量。批量运行需要可程序调用的接口，因此增加：

```bash
python -m agent.batch \
  --instruction-file /workspace/inputs/evaluation.md \
  --output-dir /logs/agent/batch \
  --web-mode snapshot \
  --snapshot /workspace/inputs/web-snapshot.json \
  --web-hosts store.steampowered.com thegameawards.com en.wikipedia.org www.gamegrin.com
```

这条命令由适配器在任务容器里启动。`batch.py` 新建 UUID Session，复用现有 `_load_instructions()`、`_memory_turn()` 和 `chat_once()`。不从日常 Session 恢复历史，也不重新实现模型循环。

关键调用仍然是：

```python
reply = chat_once(
    history,
    instructions=instructions,
    context=context,
    on_event=event,
)
```

事件回调逐次保存请求、工具参数与结果；最终回答原样写入 `answer.md`。不会从工具日志、多个候选答案或不同运行中挑出最接近标准答案的一份。

输出目录包含 `answer.md`、`trajectory.jsonl`、`metrics.json`、`config.json` 和成功运行的 `session.json`。`metrics.status=completed` 表示执行入口正常产生最终答复，是否完成题目要看后续评分。

用量逐次累加；某次请求没有返回 usage 时，保留已知累计值并设置 `usage_complete=false`。异常发生前的调用也保留记录。子 Agent 的用量单独记录，完整时再合入 Harbor 的输入、输出 Token；独立模型调用产生的额外费用仍需按实际调用另计。

网页工具继续使用第十二章的接口。适配器默认设置 `web_mode="snapshot"`，并把 `snapshot_path` 传给批处理入口；本次评测显式配置 `web_hosts`，限定可读取的来源 URL，主 Agent 和子 Agent 使用相同配置。日常 CLI 未指定 `--web-hosts` 时，online 模式可访问公开站点。固定材料模式不做 DNS 查询或网页下载，URL 只是材料的来源标识；没有收录的 URL 会明确报错。模型请求和语义评分仍需要访问各自的模型接口，`exec` 的网络配置与网页工具分开控制。

### 5. 自定义适配器怎样接到 Harbor

Harbor 支持两种常见接法：让 Agent 在任务环境内运行，或让 Agent 循环在环境外运行、通过 `BaseEnvironment` 操作任务环境。教程已有完整的本地循环，因此使用前一种方式，继承 `BaseInstalledAgent`。[官方自定义 Agent 文档](https://docs.harborframework.com/agents/custom-agents)

先理解它与 `BaseAgent` 的关系：

| 生命周期入口 | 本章做什么 |
|---|---|
| `name()` / `version()` | 标记 Agent 名称和实际运行版本 |
| `setup(environment)` | Harbor 调用的准备入口；由安装型基类组织 |
| `install(environment)` | 检查镜像中的 Agent 和依赖；本例已在构建时安装 |
| `configure(environment)` | 可放每次 trial 都要做的配置；跳过安装时仍会调用 |
| `run(instruction, environment, context)` | 上传任务文件，在容器内运行批处理入口 |
| `populate_context_post_run(context)` | 日志同步后读取本次用量，填入 Harbor 结果 |

本例不在 trial 中临时安装最新版代码。`install()` 检查预先构建好的运行环境；如果改成动态上传 Agent，则应把每次必做的上传放进 `configure()`，避免使用 `skip_install` 时漏掉。

`run()` 把 instruction 保存为 UTF-8 文件后上传，模型和凭据通过环境变量传递。任务正文没有直接拼进 shell 命令，包含换行、引号或命令符号时也不会被 shell 执行。

模型连接由 Harbor 的 `ModelConnectionSpec` 解析，再映射到教程现有的 `OPENAI_MODEL`、`OPENAI_API_KEY` 和 `OPENAI_BASE_URL`。适配器仅声明支持 Chat Completions，不将其他模型协议自动当成兼容。本章默认的固定材料模式不传入搜索服务密钥。

自定义 Agent 不必修改 Harbor 内部注册表。宿主机从 `code/` 运行时，下面这个 Python 路径可导入：

```text
evals.harbor.adapter:TutorialAgent
```

配置文件使用 `agents[].import_path` 指定它；命令行也可以通过 `--agent module.path:ClassName` 指定。这个模块需要在宿主机可导入，`agent.batch` 则需要在任务容器中可导入，两处不要混淆。

### 6. 配置模型与裁判，运行一条任务

在宿主机准备模型环境变量。已有 `code/.env` 时，可在确认内容后加载：

```bash
set -a
source .env
set +a
```

固定材料已随任务镜像提供，无需配置搜索服务。裁判使用独立变量：

```bash
export WIDESEARCH_JUDGE_API_KEY="你的裁判服务密钥"
export WIDESEARCH_JUDGE_BASE_URL="你的兼容接口地址"
export WIDESEARCH_JUDGE_MODEL="你的裁判模型名"
```

作答模型与裁判可以使用不同服务。`task.toml` 中的 `[verifier.env]` 只向评分阶段传入裁判配置；裁判调用的 Token 保存在 `judge-calls.json`，与 Agent 作答用量分开。

先检查适配器暴露的参数，再运行：

```bash
PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" harbor agent schema evals.harbor.adapter:TutorialAgent
python -m evals.harbor.configure

harbor run \
  --config evals/harbor/configs/local.json \
  --job-name ws033-single
```

`configure` 将 `OPENAI_MODEL` 写入本地配置的 `model_name`，并启用 `skip_model_parsing`，保留模型服务原生名称。生成的 `local.json` 不包含密钥，也不进入版本管理；接口地址和密钥在运行时从环境解析。Harbor 请求确认将宿主机变量提供给 verifier 时，核对上述三个裁判变量即可。

默认 `context_window=96000` 是本地估算预算，不会自动读取模型服务的容量。第八章的估算使用 JSON 的 UTF-8 字节数，日志中的 `estimated_tokens` 不等于 API 实际返回的 Token 数。长工具链可能先碰到本地限制；本例的单次任务及其工具链会完整保留，切换历史摘要模式也不会自动压缩这条工具链。

核对实际模型容量后，可以通过 `python -m evals.harbor.configure --context-window 数值` 生成适合本次模型的配置，也可以在 `harbor run` 中使用 `--ak context_window=数值` 覆盖。输入上限为该值减去输出预留和安全余量。调整预算后的尝试使用新的 job 名；若已发生上下文溢出，应先看 Agent 的 `runner.log`，随后出现的缺少答卷、收集产物失败或缺少 reward 可能只是连带结果。

`configs/widesearch.json` 明确设置 `web_mode="snapshot"`、容器内材料路径，以及一条题、一次尝试和一个并发 trial，并用 `extra_docker_compose` 合并 bwrap 所需的配置。它不是前几章的 Compose 服务。增加到多条题时，在 `tasks` 数组加入其他独立题包即可。

本例测的是批处理入口下的普通 ReAct，默认关闭子任务分派。Goal 同样可以接入外部评测，但第十四章的入口包含计划确认，需要事先定义批准策略并单独记录；本例不通过自动输入“确认”改变那套交互契约。

### 7. 打开结果，解释分数

一次运行后，宿主机会保存 job 配置、锁定输入和每个 trial 的结果。重点沿着 trial 目录检查：

```text
evals/harbor/jobs/ws033-single/
├── config.json
├── lock.json
├── result.json
└── ws_zh_033__.../
    ├── result.json
    ├── trial.log
    ├── agent/
    │   ├── runner.log
    │   └── batch/
    │       ├── answer.md
    │       ├── trajectory.jsonl
    │       └── metrics.json
    └── verifier/
        ├── metrics.json
        ├── cells.csv
        ├── judge-calls.json
        └── reward.json
```

具体文件以实际运行结果为准：没有成功进入相应阶段，就可能没有该阶段的文件。例如 verifier 故障会留下 `error.json`，不应期待它同时提供有效 reward。

可以先提取各 trial 的记录：

```bash
python -m evals.harbor.summarize evals/harbor/jobs/ws033-single
```

接着按四层证据判断：

1. **运行是否有效。** 查看 trial 异常、`reward_valid` 和 verifier 状态，区分基础环境故障、Agent 执行失败、裁判故障与正常得分。
2. **结果完成多少。** 打开原始答卷和 `cells.csv`，对照行、单元格指标；看是否遗漏条目、关联了错误公司，或混入仅获提名的游戏。
3. **过程发生什么。** 查看 `trajectory.jsonl` 的网页请求和工具结果，判断证据是否支持输出。最终文字里的“已核实”不能代替实际记录。
4. **花了多少资源。** 查看主 Agent、子任务和裁判各自的请求、Token 与耗时；未知值保留未知，不记成零。

若发现标准答案或裁判误判，先保存证据，再修订并重新评分；结果报告要保留评分版本，不能把旧分数与新规则混在一起。

### 8. 重复运行与比较版本

单次成功或失败只能说明这次尝试。可以先做三次独立运行：

```bash
harbor run \
  --config evals/harbor/configs/local.json \
  --n-attempts 3 \
  --n-concurrent 1 \
  --job-name ws033-repeat
```

这表示三个 trial，每次都有自己的容器和新 Session。不要通过恢复同一个 Session 代替重复试验。

比较两个代码版本时，先构建版本 A 并保存一批完整结果，再切换并构建版本 B，用新的 job 名运行相同任务和预算。也可以先比较一个明确配置：保持其他条件相同，将 `enable_subagents` 改为 `true`，观察整行质量、稳定性和总用量怎样变化。

这种对照测的是特定代码或配置变化的影响；不能一边换模型、一边增加预算，再把差异全部归因于某个组件。三次单题运行仍然只是小样本，完整能力判断还要扩展任务数量与类型。

报告至少保留每次 trial 的标识、版本、有效性、整表通过情况、row/item 指标、已知 Token、耗时和失败类型。基础设施或裁判错误单独统计，同时报告整批尝试总数，避免把无法评分的尝试静默删掉。

**本章验收：** 能说明 Goal 内部验收与外部系统评测的分工；能在宿主机运行 Harbor，将现有 Agent 接到独立任务容器；能解释原题、环境、适配器和 verifier 的数据流；能区分整表通过、部分完成和评测故障；能用同一任务重复运行并比较版本，从答卷、评分明细和轨迹解释结果。

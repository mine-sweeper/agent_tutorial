# 第 16 章：节省 Token——从逐条请求找到浪费

前面已经用 Context 控制输入范围，用 Skill 按需加载工作方法，也让子 Agent 在独立上下文中调查。Agent 能处理的事情更多了，但同一个问题可能仍然反复读取材料，把无关正文带进后续请求，或者为一个小任务启动多个子 Agent。

本章解决的问题是：**在保留任务要求与必要证据的前提下，减少不必要的输入、输出和模型调用。** 先逐条查看 LLM 请求，再比较节省 Token 的方法，最后用现有 Agent 直接做全文读取／按需检索对照。第八章重点是有限窗口里保留什么；本章重点是哪些内容和调用可以少花，以及删减后有没有漏掉条件。

## 第一部分：先看 Token 花在哪里

### 1. 一次任务为什么会反复消耗 Token

继续使用第八章的周末出行材料：两名成人带一名 8 岁儿童，周日不自驾，预算 180 元，需要判断亲子观鸟的费用与参加条件。

第一次请求可能只有规则、问题、附件路径与工具说明。模型读取活动指南后，指南进入第二次请求；再读场馆说明后，两份材料进入第三次请求。活动指南不仅在读到时计算一次，后续请求也可能反复携带它。模型再调查交通、核对条件、组织答案，任务总输入可能远大于三份材料本身。

按需检索可以减少无关正文，但也可能增加“先搜索、再读片段、发现缺口、继续补读”的请求。所以不能只展示某一次输入变短，就宣布整个任务更省。

先同时看几项指标：

| 指标 | 帮我们判断什么 |
|---|---|
| 完成情况与错误类型 | 是否保留了费用、年龄、预约和天气等要求 |
| 累计输入、输出 Token | 整个任务实际发送和生成了多少内容 |
| 请求数、工具调用数 | 是否因反复搜索、补读或修复增加往返 |
| 缓存读取、写入量 | 重复输入中哪些被复用，哪些新写入缓存 |

质量是比较条件。把漏掉入园费的回答变得更短，不算完成了同样的任务；预算耗尽后提前停止，也不能当作一次低成本成功。失败后的重试和修复都要计入消耗。

### 2. 从 API 响应看这一条请求

项目继续使用 OpenAI-compatible Chat Completions。下面是字段格式示意，数字仅用于解释，不是本章实测：

```json
{
  "usage": {
    "prompt_tokens": 12000,
    "completion_tokens": 600,
    "total_tokens": 12600,
    "prompt_tokens_details": {
      "cached_tokens": 8000
    }
  }
}
```

`prompt_tokens` 是本次输入总量，`completion_tokens` 是本次输出量；`cached_tokens` 表示输入中从缓存读取的部分。这里的 8000 已经包含在 12000 里，不能再相加。输入包括实际发送的规则、工具说明、历史和工具结果，不只是用户新输入的那句话。[Chat Completions API 字段说明](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

有些模型或服务还返回缓存写入量、推理 Token 等细分字段。细分量通常属于对应总量的一部分，也不能重复累计。兼容服务可能使用不同字段或统计口径；本章保留原始 `raw_usage`，只把能明确识别的字段用于统一展示。字段未返回时显示“未知”，不能当成零，也不能根据本地文本长度反推实际账单。

API 的 usage 告诉我们用了多少，却不会逐段指出“这份文档花了多少 Token”。要定位内容，需要把这次请求与前面的工具返回、实际消息及下一次请求对应起来。第八章的 UTF-8 字节估算仍用于发送前的预算检查，服务返回的 usage 才用于发送后的用量分析。

### 3. 缓存命中之后，输入并没有消失

提示缓存复用的是符合服务条件的重复输入前缀。稳定的规则和工具说明放在前面，当前问题与变化材料放在后面，通常更容易复用；但是否命中要看实际返回的 `cached_tokens`，不能只凭两次文字看起来相似来判断。[提示缓存说明](https://developers.openai.com/api/docs/guides/prompt-caching)

缓存不是省略材料的替代方案：无关内容即使命中缓存，仍然进入模型上下文。也不要为了凑缓存长度填充无用文字。缓存条件与计价以所用服务为准，命中量不能从输入总量中删除后再宣称少用了 Token。

缓存量帮助解释费用差异，但本章比较 Token 时仍使用完整的输入、输出量。服务没有返回缓存量时就保留未知，不能把缺失值当成零命中。

主模型变便宜也不代表整个任务变便宜。摘要、路由、所有子 Agent、VLM 都属于作答消耗；不能只看主 Agent 的窗口就声称整个任务变省了。

### 4. 可以从哪些地方优化

先从逐次记录判断瓶颈，再选择方法：

| 方法 | 主要收益 | 代价与适用条件 |
|---|---|---|
| 按需检索、分段读取 | 减少无关材料进入上下文 | 可能漏检或增加补读；要保留跨文件条件 |
| 精简工具返回 | 减少网页杂项、冗长日志和重复字段 | 保留来源、失败状态和完整结果回读入口，不能静默截掉证据 |
| 整理历史、减少重复内容 | 降低后续请求反复携带旧消息的量 | 摘要有额外调用，也可能漏掉用户约束 |
| 稳定提示前缀、使用缓存 | 降低重复输入的处理成本 | 受模型、服务与实际命中情况影响 |
| 路由 | 简单问题使用低成本回答路径 | 分类本身有开销，错分可能让需要工具的问题被直接回答 |
| 模型分工 | 把边界明确的简单步骤交给合适模型 | 要验证质量；更换模型不能自动保证整体更省 |
| 合理使用 Sub-agent | 隔离中间材料，分派独立工作 | 额外调用、重复调查、交接和核对都可能增加成本 |
| 合并独立工具调用 | 减少一次请求只做一个小动作造成的往返 | 需要下一步依赖前一步结果时仍要分步；并行本身不保证减少 Token |
| 设置预算上限 | 限制最坏情况下的消耗 | 触顶仍是未完成，要保留缺口与原因 |

这张表不是要求一次全部启用。比如输入主要来自一份数万字的网页，就先检查读取范围；如果每次输入不长，却为简单问题反复调用模型，就先检查能否减少往返。换模型、用缓存可以降低费用，但不自动等于减少了 Token 数量。

### 5. 输出和往返也会消耗 Token

只缩短输入还不够。让模型重复抄写材料、在每次中间交接里重述整份任务，或者输出用户没有要求的长报告，都会增加输出；这些内容留在后续上下文里时，还会再次成为输入。

可以把交付要求写清楚：列出必要计算、结论、依据和未知项，不复制整份原文。工具结果只返回需要的字段或片段，完整记录留在可回读的位置。若几项读取没有前后依赖，可在一次工具调用中完成，减少多次“模型提出一个小动作—等待结果—再提出下一个”的往返。

`max_tokens` 或本地输出预留只是上限，不是一定消耗的数量。把上限压得过低可能截断回答或工具参数，随后重做反而花得更多。先观察实际输出，再限制冗余；不能为了省 Token 删掉用户要求的检查。

### 6. 路由：简单问题走更轻的路径

“海陆风是怎样形成的？”通常可以凭通用知识回答；“根据三份附件计算周日出行费用”需要实际读取材料。可以先让一个低成本模型分类：明确是简单独立问题时，只带精简 system prompt 和当前问题，调用低成本模型直接回答；需要工具、复杂推理或不确定时，进入原有 Agent。

```text
独立的新问题 → 低成本模型分类
                  ├─ 简单、无需工具 → 低成本模型回答
                  └─ 需要工具或不确定 → 原有 Agent 循环
```

本章把分类和回答分成两次调用，方便检查分类准确性与各自用量。不能只计回答那一次。若直接使用原 Agent 只需一次请求，新增分类可能反而增加 Token；请求中简单问题所占比例，也会影响路由是否划算。

分类通常只需要一个简短决定，可以选择不进行长推理的小模型，或在服务支持时关闭分类阶段的思考。路由也可以考虑 Jev 这类专门的决策模型：在预设候选路径中返回结构化选择，后续回答仍交给 LLM。感兴趣可以阅读 [Jev 介绍](https://typesafe.ai/blog/introducing-system-one-models-and-jev)。

“不用工具”不等于“低成本模型一定能胜任”。复杂推理仍应走原路径。误把附件题、实时信息题或执行请求分到直接回答，是需要重点检查的失败。分类格式不合法、分类服务失败或直接回答截断时，程序回到原有 Agent，已经发生的调用仍保留在记录中。

### 7. 合理使用 Sub-agent

第十二章的实验已经观察到：使用子 Agent 可能增加总开销。每个子任务都要加载背景、独立调查、返回结果，主 Agent 还要核对。主窗口变短，并不意味着所有窗口的 Token 总和减少。小任务或步骤紧密相依的工作，直接在主循环完成可能更合适。

对能独立展开的调查，可以比较主 Agent 直接完成、串行分派和并行分派。串行分派保留上下文隔离，但不带来并行等待收益；并行分派可能更快，也可能因重复工作或最慢的子任务拖住整体。仍要比较整个任务的质量、总用量与总耗时。

Anthropic 也讨论过多 Agent 的额外 Token 与协调代价。[研究系统的工程实践](https://www.anthropic.com/research/multi-agent-research-system) 另一篇文章提出，部分子 Agent 的工作可以合并回主循环，由 Skill 和工具按需提供能力，是否合并由评测决定；感兴趣可以阅读[补充材料](https://claude.com/resources/articles/building-agents-when-to-fold-subagents-into-your-main-agent-loop)。

## 第二部分：对照代码分析与动手实现

### 1. 在统一调用层记录每一次请求

本章继续修改同一个 `code/` 项目。一次请求的记录路径是：

```text
single / chat / batch / Goal / 子 Agent
    → 组合消息、选择上下文
    → llm.create_chat_completion
    → 写 llm_request → 调用 API → 写 llm_result
    → 工具执行或最终回答
```

[llm.py](../code/agent/llm.py) 给每次 API 调用生成独立 `request_id`。请求发出前记录模型、用途、消息结构和摘要；取得响应后记录实际模型、completion ID、服务请求 ID（若返回）、用量、结束原因和单次耗时。失败时记录异常类型，不把服务错误原文写进请求记录。

[request_trace.py](../code/agent/request_trace.py) 用当前执行范围绑定记录文件和用途。Session 自动把记录放到 `.session-state/<UUID>/requests.jsonl`；摘要标为 `summary`，Goal 标为 `goal_plan`、`goal_exec`、`goal_verify`，子 Agent 在自己的 Session 下记录。子任务的记录不会伪装成主模型请求。

普通记录为每条消息保存角色、工具调用 ID、字节数和 SHA-256，便于比较内容是否相同；不保存正文。显式启用 `--trace-context` 后，`llm_request.request_content` 还会保存本次实际消息和工具定义。这个选项可能记录用户资料，按当前任务材料管理即可。

每条 `llm_request` 与 `llm_result` 通过同一个 ID 配对。只有开始记录、没有结果记录时，查看命令显示 `pending`：进程可能被终止，但不能由此断定服务端没有消耗。API 返回完成也不等于任务通过；`finish_reason=length` 的输出仍要计费，程序不能执行其中被截断的工具参数。

独立 VLM 脚本沿用第十三章的记录，不经过这层主 Agent 调用接口，需另外汇总。主、子请求分开统计，也避免把分派返回的累计值和原始子请求重复相加。

### 2. 跑一题，逐条看变化

在宿主机 `code/` 下更新容器：

```bash
conda run -n agent_tutorial docker compose up -d --build
conda run --no-capture-output -n agent_tutorial docker compose exec agent \
  python -m agent single --context-mode full --context-window 96000 \
  --disable-subagents --trace-tools --trace-context \
  --attachments inputs/weekend-trip/activities.md inputs/weekend-trip/venues.md inputs/weekend-trip/transport.md
```

输入：

> 两名成人带一名 8 岁儿童，不自驾，周日预算 180 元。判断亲子观鸟的费用和参加条件，请先逐份读取附件全文，引用文件与原文行号，说明尚未确认的事项。

用终端显示的 UUID 替换下面的 `UUID`。这条命令在宿主机读取已挂载回来的记录，不会发出新的模型请求：

```bash
conda run -n agent_tutorial python -m agent.profile .session-state/UUID/requests.jsonl
```

表格逐行列出请求 ID、用途、模型、输入、缓存命中、缓存写入、输出、耗时和状态。查看后，选出输入增长最大的一条，回到同一 Session 的 `trace.log`，确认它之前执行了什么工具；再打开该 ID 的 `llm_request.request_content`，核对实际进入请求的材料。

按这个顺序检查：第一次读取后输入增加多少？下一次是否仍携带同一份材料？缓存实际命中多少？最终生成表格的请求，是否还携带大量不相关正文？是否为一个本可以合并的读取过程增加了多次模型往返？不要仅凭输入增加就归咎于某个文件，要核对消息内容与工具调用 ID。

没有启用全文记录时，可以先用消息摘要找到新增或变化的消息，再按文件来源和工具轨迹回查。普通日志中的 `model_usage` 也有逐次用量，但终端可能夹杂工具日志；请求文件更便于一条条配对。

### 3. 简单问题实验：只问一句“你好”

先用一个完全不需要材料或工具的问题，看看路由本身带来了什么变化。实验输入放在 [hello.md](../code/inputs/token-demo/hello.md)，内容只有“你好”。不导入附件，不恢复旧会话，也不增加任务说明。

在 `.env` 中填写同一接口下有权限使用的路由模型：

```dotenv
ROUTER_MODEL=填写路由模型名
```

它与主模型共用 `OPENAI_BASE_URL` 和 `OPENAI_API_KEY`。更新 Compose 后，在 `code/` 下分别运行两次：

```bash
docker compose exec -T agent python -m agent.batch \
  --instruction-file inputs/token-demo/hello.md --output-dir /tmp/hello-plain \
  --context-window 32000 --output-reserve 2048

docker compose exec -T agent python -m agent.batch \
  --instruction-file inputs/token-demo/hello.md --output-dir /tmp/hello-route \
  --context-window 32000 --output-reserve 2048 --route --router-thinking off
```

这里显式关闭分类阶段的思考，避免依赖 `.env` 或服务默认值；路由到简单分支后，回答请求也固定关闭思考。

主模型配置、用户输入、窗口和输出上限相同，只切换是否启用路由；路由使用事先配置的模型，并为简单回答组装精简提示词。每次都由 Harness 创建新 Session。两条路径的区别是：

| 路径 | 预期调用过程 | 应计入的消耗 |
|---|---|---|
| 不使用路由 | 主模型收到规则、“你好”和工具定义，直接回复 | 这一次主模型请求 |
| 使用路由 | 路由模型分类，再用路由模型直接回复；两次都不提供工具定义 | 分类与回答两次请求的总和 |

即使主模型实际没有调用工具，工具定义仍可能占输入。路由可能省掉这部分输入，却新增一次分类；不能仅凭“用了低成本模型”就推断 Token 更少或响应更快。

先看两份回答，再比较整个任务：

```bash
docker compose exec -T agent cat /tmp/hello-plain/answer.md
docker compose exec -T agent cat /tmp/hello-route/answer.md
docker compose exec -T agent python -m agent.compare_usage /tmp/hello-plain /tmp/hello-route
docker compose exec -T agent python -m agent.profile /tmp/hello-plain
docker compose exec -T agent python -m agent.profile /tmp/hello-route
```

回答只需自然回应问候，不能编造已读取材料或执行操作。对照表列出实际路径、请求数、工具数、累计输入与输出、缓存命中和 Agent 总耗时。逐条请求里，不使用路由时通常只有一次 `main`；路由成功时应看到 `route` 与 `direct`。如果显示“路由→Agent”，说明发生了回退，应检查原因，不能将它说成成功使用了直接回答路径。

“你好”本来就能一次回答，因此两次低成本请求也可能比一次主模型请求更慢，甚至花更多 Token。缓存命中量是输入的一部分，不另加一次；不同模型按各自用量和价格计算费用，没有价格依据时不比较费用。

换用新的输出目录，各重复三次，并交替两组的先后顺序，观察请求数、Token 与耗时的波动。总耗时包含分类和回答，不能只取最后一次生成问候的时间；新 Session 也不保证服务端缓存被清空。

下面回看优化前的一组基线结果：当时尚未显式关闭分类思考，简单分支也仍带完整的应用规则。主模型为 `deepseek-v4.1-flash`，路由模型为 `qwen3.6-plus`。两条路径各运行三次，均正常回应问候，没有调用工具，路由组也都成功进入了 `direct`。下表为三次运行的平均值：

| 路径 | 请求数 | 输入 Token | 输出 Token | 缓存命中 Token | Agent 总耗时 |
|---|---:|---:|---:|---:|---:|
| 不使用路由 | 1 | 4534.3 | 66.3 | 2304 | 1.67 秒 |
| 使用路由，包含分类 | 2 | 3706.3 | 744.0 | 未知 | 14.25 秒 |

这组配置减少了输入，但分类增加了输出和等待。逐条检查发现，第二次分类本身就用了 22.51 秒；服务报告输出 1280 Token，其中推理 Token 为 1270，最终分类 JSON 却很短。可见回复的长度不能代表实际生成用量。路由模型没有返回缓存命中量，不能将未知写成零命中。

这里只比较了一个模型组合和一个问候，不据此推断所有路由方案的表现。换模型会同时改变分词、生成行为和单价，不能将差异全部归因于省掉工具定义；要选择能高效完成分类的模型，再对实际问题分布做相同对照。

若要单独观察分类思考的开销，保持两个模型和提示词不变，另开目录对照服务默认设置与关闭设置：

```bash
docker compose exec -T agent python -m agent.batch \
  --instruction-file inputs/token-demo/hello.md --output-dir /tmp/hello-route-default \
  --context-window 32000 --output-reserve 2048 --route --router-thinking default

docker compose exec -T agent python -m agent.batch \
  --instruction-file inputs/token-demo/hello.md --output-dir /tmp/hello-route-no-thinking \
  --context-window 32000 --output-reserve 2048 --route --router-thinking off

docker compose exec -T agent python -m agent.compare_usage /tmp/hello-route-default /tmp/hello-route-no-thinking
docker compose exec -T agent python -m agent.profile /tmp/hello-route-no-thinking
```

`--router-thinking off` 给分类请求添加 `extra_body={"enable_thinking": False}`；`default` 则让分类请求不发送这个字段。简单回答分支无论分类开关如何设置，都固定发送 `enable_thinking=false`；普通 Agent 和失败回退仍使用主模型原有设置。这里使用的是当前 Qwen 服务的扩展参数，不是所有 OpenAI-compatible 服务都支持的统一开关。也可在 `.env` 设置 `ROUTER_THINKING=off` 后更新 Compose。接口不支持或请求失败时，仍按原逻辑回退，失败消耗不能漏算。[Qwen 参数说明](https://www.alibabacloud.com/help/en/model-studio/qwen-api-via-openai-chat-completions)

检查用途为 `route` 的请求记录是否保存了 `enable_thinking=false`，再核对它实际返回的输出与推理 Token。只有发送了参数，不能证明服务真的执行了；未返回的推理用量保留未知。将默认设置和关闭设置交替运行三次，比较分类这一步及整个任务的消耗，不把直接回答的变化全归因于分类开关。

下面是尚未关闭简单回答思考时的历史对照：同一模型组合下，交替运行两种分类设置，各三次，得到平均值。这是另一轮对照，应在本表内比较，不能直接拿上一轮的耗时相减：

| 分类设置 | 分类输出 Token | 分类耗时 | 整个任务输出 Token | 整个任务耗时 |
|---|---:|---:|---:|---:|
| 服务默认设置 | 300 | 5.99 秒 | 497.7 | 10.20 秒 |
| 关闭分类思考 | 5 | 0.99 秒 | 277.0 | 6.41 秒 |

六次均成功进入直接回答路径，且没有调用工具。关闭设置下，分类请求记录确实为 `enable_thinking=false`，三次分类输出都只有 5 Token；服务未返回推理 Token 字段，仍记为未知。这轮主要减少了分类生成的开销；当时直接回答仍使用默认思考设置，推理用量存在波动，所以整个任务没有缩短到一秒。

分类已经足够短之后，还要检查直接回答收到什么。完整 Harness 的规则包含文件、命令、项目、Skill 和记忆说明，对“你好”没有必要。简单分支现在使用独立的 `simple_answer.md`：

```text
你是一名友好的助手，用用户使用的语言简洁、准确地直接回答问题。
信息不足时说明不确定，不编造事实，也不声称做过未执行的操作。
```

分类成功后，程序只发送这两行和当前用户消息；普通 Agent 的规则仍保留给需要工具、项目背景或历史的任务。除了检查 `tools` 参数，还要检查 system 消息里是否仍夹带 Skill 目录和执行说明，不能只撤掉函数定义就认为输入已经精简。

下面也是关闭简单回答思考之前的历史对照。将普通 Agent、完整提示词路由基线与精简提示词路由交替运行，各三次；两个路由组都关闭分类思考，直接回答使用相同模型和默认思考设置，只改变直接回答的 system prompt：

| 路径 | 请求数 | 总输入 Token | 总输出 Token | 整个任务耗时 |
|---|---:|---:|---:|---:|
| 普通 Agent | 1 | 4528.0 | 38.7 | 1.01 秒 |
| 路由，完整提示词基线 | 2 | 3715.3 | 78.3 | 2.86 秒 |
| 路由，精简提示词 | 2 | 167.0 | 240.0 | 5.31 秒 |

这轮简单回答请求的 system 消息只有 62 字符，输入为 50 Token；另有分类输入 117 Token，因此整条路由累计输入为 167 Token。实际请求中没有工具定义或 Skill 目录，消息只有 system 与当前 user。完整提示词基线的 system 消息约有 6769 字符，包含了 Skill 和运行说明，即使未提供函数定义也仍然占输入。

可以确认的是输入大幅减少；耗时和输出没有同步降低，因为当时回答模型仍保留思考，本轮精简组的生成量反而更多。这个小样本不能证明短提示词必然更快，应继续把输入、实际生成用量和等待时间分别观察。

最后关闭简单回答本身的思考。为了只观察这一项，两组都使用精简提示词、同一个路由模型，分类都关闭思考；回答默认组不发送扩展字段，关闭组发送 `enable_thinking=false`。交替运行各三次，得到下面的平均值：

| 简单回答设置 | 请求数 | 总输入 Token | 总输出 Token | 整个任务耗时 |
|---|---:|---:|---:|---:|
| 服务默认思考 | 2 | 167.0 | 256.0 | 5.66 秒 |
| 关闭思考（当前实现） | 2 | 169.0 | 13.0 | 1.80 秒 |

六次都正常回应问候，没有回退或调用工具。默认组的回答请求报告了 235～243 个推理 Token；关闭组的回答输出均为 8 Token，加上分类的 5 Token，整个任务共 13 Token。关闭组没有返回推理用量字段，仍标记为未知，不能自行补零。两组消息文本相同，但服务报告的输入计数略有差异，表中保留实际返回值。这说明本例需要同时检查输入提示词和输出推理，不能只看最后显示给用户的那句话；也不能由三次问候实验推断所有简单问题都更快。

当前实现固定关闭简单回答的思考；前面保留默认思考的结果用于解释优化过程。重新运行本节命令时，应以新 Session 的请求记录为准。

再看一组独立实测，把费用也算进去。普通路径使用 `deepseek-v4.1-flash`，路由的分类和简单回答都使用 `qwen3.6-plus`，两步均关闭思考：

| 路径 | 请求数 | 工具数 | 输入 Token | 输出 Token | 缓存命中 Token | 总耗时 |
|---|---:|---:|---:|---:|---:|---:|
| 不使用路由 | 1 | 0 | 4539 | 13 | 2304 | 1.251 秒 |
| 路由→直接回答 | 2 | 0 | 169 | 13 | 未知 | 2.157 秒 |

按 2026 年 12 月 5 日核对的百炼华北2（北京）实时调用公开原价，统一按闲时计算，不计免费额度或优惠。DeepSeek 的输入、缓存命中输入、输出单价在闲时分别为 **1、0.02、4 元/百万 Token**；闲时为北京时间 22:00 至次日 8:00。Qwen 在单次输入不超过 256K 时，普通输入、输出分别为 **2、12 元/百万 Token**。价格来源见 [DeepSeek 百炼模型页面](https://bailian.console.aliyun.com/cn-beijing/model/market/detail/deepseek-v4.1-flash)、[DeepSeek 价格与时段说明](https://help.aliyun.com/zh/model-studio/deepseek-v4-1-flash) 与 [Qwen 模型价格](https://help.aliyun.com/zh/model-studio/qwen3-6-plus)，调用时段和优惠以实际账单为准。

缓存命中包含在总输入中，所以普通路径的未命中输入是 `4539 - 2304 = 2235`。费用分别计算为：

```text
普通路径（闲时）
= (2235 × 1 + 2304 × 0.02 + 13 × 4) / 1,000,000
= 0.00233308 元

路由路径（全部输入按普通输入价估算）
= (169 × 2 + 13 × 12) / 1,000,000
= 0.000494 元
```

路由组没有返回缓存量，不能据此说缓存命中为零；这里仅按全部输入收普通输入费估算，不视为核实后的账单。两个路由请求使用同一模型且都落在同一价格档，因此可以先合计用量再计算；换成不同模型或价格档时必须逐条计算。本地入口叫 `agent.batch`，仍然发送实时请求，不适用云端 Batch File 半价。

这组数据里，路由的总 Token 从 `4539 + 13 = 4552` 降到 `169 + 13 = 182`，减少约 **96.0%**；按上面的估算，费用比普通路径低约 **78.8%**。但耗时从 1.251 秒增加到 2.157 秒，多了 **0.906 秒，约 72.4%**。少输入了很多 Token，仍未抵消两次串行请求带来的等待；其中包含网络、排队和生成时间，不能全部归因于分类模型的计算。

如果每次都保持这组用量，1 万次请求对应普通路径约 23.33 元，路由约 4.94 元。对即时问候，是否值得多等接近一秒，要结合交互体验；对大量重复请求，累计费用可能更值得关注。这只是同等用量下的算术放大，不是吞吐量或后续缓存命中的预测。

因此，Token、费用、延迟要分别比较：本例 Qwen 的普通输入、输出单价甚至高于 DeepSeek 闲时单价，仍因输入大幅减少而省钱；主模型已有大量缓存命中，又让费用下降幅度小于 Token 下降幅度。保持回答质量后，再按实际流量、价格、缓存和耗时选择路径，不能仅凭模型名称或请求数下结论。单次结果也不足以判断稳定延迟，应交替复测后再比较分布。

[routing.py](../code/agent/routing.py) 从 [route.md](../code/agent/prompts/route.md) 读取分类提示词，只接受明确的分类 JSON。直接路径只处理没有附件、没有项目、没有已完成对话历史的独立问题；其余保留原有 Agent。简单回答使用独立的 [simple_answer.md](../code/agent/prompts/simple_answer.md)，只包含角色、回答语言、简洁准确与不编造事实的要求，不加入普通分支的项目规则、Skill 目录、工作区或记忆说明，也不提供工具定义。它采用 32,000 的本地窗口和 2048 的输出预留；分类输入过大或直接回答输入超限时回到原路径。容量需要按实际模型调整。

还可以用“用三句话解释海陆风是怎样形成的”重复这组实验，再用“查询今天的天气”检查它是否交给原 Agent。`single --route` 和 `chat --route` 也提供同一路由；后续追问保留原有历史处理，`--disable-tools` 不与路由同时启用，Goal 不经过这条直接回答路径。

### 4. 直接比较全文读取与按需检索

继续使用三份周末出行材料。问题保存在 [question.md](../code/inputs/token-demo/question.md)，两次使用同一模型、问题、材料、工具与预算，只改变读取要求。每次 batch 都会新建 Session，不恢复上一组的结果。

在 `code/` 下执行：

```bash
docker compose exec -T agent python -m agent.batch \
  --instruction-file inputs/token-demo/question.md --output-dir /tmp/token-full \
  --reading-mode full --trace-context \
  --attachments inputs/weekend-trip/activities.md inputs/weekend-trip/venues.md inputs/weekend-trip/transport.md

docker compose exec -T agent python -m agent.batch \
  --instruction-file inputs/token-demo/question.md --output-dir /tmp/token-retrieval \
  --reading-mode retrieval --trace-context \
  --attachments inputs/weekend-trip/activities.md inputs/weekend-trip/venues.md inputs/weekend-trip/transport.md
```

[batch.py](../code/agent/batch.py) 复用原来的 Agent 循环，两个读取选项只添加不同的读取要求。全文组要求逐份读取全文；检索组要求在明确的附件路径用 `rg -n` 定位，再通过 `nl -ba` 和 `sed` 查看相邻段落，缺少信息时继续补读。原文件一直保留，不预先替模型挑出正确答案所在的片段。

输出目录必须为空，避免混进上次记录；重复实验时换成 `/tmp/token-full-2` 等新名称。这些 `/tmp` 结果在容器内，下面也在同一个容器查看：

```bash
docker compose exec -T agent python -m agent.compare_usage /tmp/token-full /tmp/token-retrieval
docker compose exec -T agent python -m agent.profile /tmp/token-full
docker compose exec -T agent python -m agent.profile /tmp/token-retrieval
docker compose exec -T agent cat /tmp/token-full/answer.md
docker compose exec -T agent cat /tmp/token-retrieval/answer.md
```

[compare_usage.py](../code/agent/compare_usage.py) 汇总两次运行的输入、输出、缓存命中、请求数与统计完整性，不负责给答案打分。先核对两份回答：

| 检查项 | 两组都应保留什么 |
|---|---|
| 费用 | 儿童活动费 60 元、入园费 75 元、往返接驳 20 元，已知必要小计 155 元 |
| 年龄 | 8 岁在 7—12 岁范围内 |
| 范围 | 小计在 180 元预算内，但不包含未确定的家到总站费用 |
| 预约和天气 | 已登记不等于确认；小雨照常，暴雨或雷电预警取消，当前材料不能确认当天状态 |
| 引用 | 原文件和行号支持对应结论，没有把猜测写成事实 |

接着打开输出目录的 `trajectory.jsonl`，检查实际读了什么。配置名称只是给模型的要求，不保证模型照做。查看命令会将检索组的 `read_file` 全文读取标为偏离；若通过 `exec` 阅读，仍需核对命令范围及是否截断。不能把偏离策略的尝试直接归为按需检索，再据此解释 Token 差异。

这次对照要回答：两组都保留必要条件了吗？累计输入和输出各减少多少？是否为了补读增加了请求？同一份内容又被携带了几次？缓存命中有没有改变？有的单次输入变短，整个任务却可能用得更多，这同样是需要记录的结果。

### 5. 怎样保留有效的节省

先改一个地方，再重跑同一问题。如果少读一笔入园费就省了 Token，应撤回；如果答案完整、累计输入输出减少，再考虑保留。不要同时换模型、删材料、改输出格式，然后把所有变化归因于检索。

可以将预算改为 150 元，检查是否仍正确识别已知小计超出 5 元；再补充“我们从社区总站出发”，检查是否不再保留家到总站费用未知。这些变化帮助发现删减时遗漏的条件。每个问题都分别运行两种读取方式，不能将不同问题的消耗直接比较。

路由对照同样计入分类请求；Sub-agent 对照沿用第十二章的主 Agent 直接完成、串行分派与并行分派，把主、子用量一起累计。缓存与低成本模型可能降低费用，但不一定减少 Token；并行可能缩短等待，却不一定少用 Token。判断时先说清楚自己实际改善了哪一项。

程序侧可以运行：

```bash
docker compose exec -T agent python -m unittest discover -s tests -v
```

固定响应检查记录、路由回退和用量计算；真实问题的对照检查是否减少消耗并保留必要内容。程序检查通过，不代表某种写法在所有任务里都更省，也不预设固定的节省比例。

**本章验收：** 能逐条找到输入、输出与缓存量，并对应到实际消息；能找出重复携带的材料、不必要的长输出和模型往返；缺失用量不当作零，分类与子任务不会漏算；能比较检索、工具结果精简、历史整理、缓存、路由、模型分工与 Sub-agent 的取舍；直接运行同一问题的两种方案，在保留答案必要内容的前提下判断是否真正节省 Token。

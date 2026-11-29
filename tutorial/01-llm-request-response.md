# 第 1 章：一次 LLM 请求里有什么？

用户在聊天框里问：“水为什么会结冰？”几秒后，屏幕上出现了一段回答。我们看到了结果，却还不知道程序做了什么：它把什么发给了模型？模型返回的又是什么？

这一章从一个最小请求开始。我们会分别运行单轮提问和多轮对话，观察消息、响应、结束状态和 token 用量。先不加工具，也不写 system prompt；下一章再给助手补上长期稳定的角色和做事规则。

## 第一部分：先用通俗语言认识一次模型调用

### 聊天框背后有一次请求

可以把一次模型调用想成把一张写好的纸条交给模型，再读回它交还的纸条。聊天界面负责让人输入和阅读；真正与模型通信的是后端程序。

一个简单的请求通常包含：

- **模型名称**：告诉服务端要由哪个模型处理。
- **输入**：本章使用一组消息，每条消息有角色和内容。
- **认证信息**：证明程序有权调用该服务。它是密钥，不能写进源代码或打印到日志。

模型响应除了回答文本，通常还包含响应编号、状态和用量等信息。某些请求也可能返回结构化内容或工具调用；这章不执行工具，只先认识“模型返回的不一定只有一段普通文本”。

### 消息角色说明“谁在说话”

一段对话可以表示成消息列表。比如问一个常规的科学问题：

```json
[
  {"role": "user", "content": "水为什么会结冰？"}
]
```

`user` 是用户发来的内容。模型回答之后，程序可以把它作为一条 `assistant` 消息记下来：

```json
[
  {"role": "user", "content": "水为什么会结冰？"},
  {"role": "assistant", "content": "水温降到冰点附近时，水分子会排列成稳定的晶体结构，于是形成冰。"},
  {"role": "user", "content": "那盐水呢？"}
]
```

在第二轮请求中，程序把这些消息一起发给模型。模型因此能看到前文，并围绕“它”继续回答。模型不会因为终端窗口还开着就自动知道之前说过什么；在本章的实现里，是程序保存了 `history`，并在每轮请求中重新发送它。

这里的 `user`、`assistant`、`content` 是本示例所用 OpenAI Responses API 的具体表示。不同服务可能有不同字段或消息结构；“区分消息来源并提供必要上下文”是通用思路，字段名不是所有 API 的统一标准。

### 单轮和多轮有什么区别？

单轮对话只发当前问题：

```text
请求：user(当前问题)
返回：assistant(回答)
```

多轮对话会在后续请求里携带已有消息：

```text
第 1 次：user(问题一) → assistant(回答一)
第 2 次：user(问题一), assistant(回答一), user(问题二) → assistant(回答二)
```

本章用程序内存中的列表保存消息。关掉程序，列表随进程结束而消失；将来做 HTTP 服务时，不能把所有用户的历史放进同一个全局列表，需要按会话分别保存。这会在 Session 章节展开。

### 什么是 token 用量？

模型并不是按“字数”直接处理文本，而是把文本拆成 token。响应通常会报告输入和输出用了多少 token，便于观察请求大小、延迟和成本变化。不同模型的切分方式和计费规则可能不同，因此这里记录服务实际返回的用量，不用字符数冒充 token 数。

日志只记录模型名、消息条数与角色、字符总长度、响应编号、状态、耗时和 token 数，不记录 API Key 或用户对话原文。调试日志也可能接触敏感信息，是否记录内容应由应用的隐私和安全要求决定。

### 本章用哪个 API？

本章用 OpenAI Python SDK 调用 OpenAI Responses API。SDK 把 HTTP 请求和响应封装成 Python 对象；程序从 `response.output_text` 读取合并后的文本，并从 `response.usage` 读取用量。Responses API 的原始响应还有 `output` 数组，里面可能出现不同类型的项目，不能假定原始响应永远只有一个文本块。

这是一个具体实现示例，不代表所有 LLM 服务都有同样的 `responses.create`、`output_text` 或 `input_tokens` 字段。换 provider 时，需要对照它自己的文档替换适配层。

### 对照 Chat Completions 看请求和响应字段

本节介绍的是 OpenAI-compatible API 的字段和格式；不同 API 的字段、参数支持和响应格式可能有差别，实际使用时请以所接入服务的 API 文档和实际返回为准。

OpenAI 还提供 `openai.chat.completions.create`。它用 `messages` 表示对话，下面是一个简化的非流式请求：

```python
completion = client.chat.completions.create(
    model="你的模型名称",
    messages=[
        {"role": "user", "content": "水为什么会结冰？"},
    ],
)
```

关键请求字段可以这样读：

| 字段 | 作用 |
|---|---|
| `model` | 指定处理请求的模型。能否调用由账号权限和模型可用性决定。 |
| `messages` | 按顺序提供本轮完整对话上下文。多轮时通常包括之前的 user 消息和 assistant 回复。 |
| `role` | 标明每条消息的来源，例如 `user`、`assistant`；Chat Completions 也支持开发者指令角色。 |
| `content` | 该条消息的内容。纯文本时是字符串；支持多模态的模型还可以接收结构化内容块。 |
| `max_completion_tokens` | 可选的生成长度上限；它限制生成 token 数，不是输入总长度，并且可能包含模型用于推理的 token。模型支持情况可能不同。 |
| `temperature` | 可选的采样参数，影响输出随机性；本章省略它，使用接口默认值。不同模型支持情况可能不同。 |
| `stream` | 可选布尔值，设为 `true` 时响应以分片流式返回；本章先用完整响应。 |

一个简化的响应形状如下：

```json
{
  "id": "chatcmpl-example",
  "object": "chat.completion",
  "model": "模型名称",
  "choices": [
    {
      "index": 0,
      "message": {
        "role": "assistant",
        "content": "水温降低时，水分子会排列成稳定的晶体结构，因此形成冰。"
      },
      "finish_reason": "stop"
    }
  ],
  "usage": {
    "prompt_tokens": 20,
    "completion_tokens": 16,
    "total_tokens": 36
  }
}
```

使用 Python SDK 时，可以这样从响应对象中取字段：

```python
answer = completion.choices[0].message.content
usage = completion.usage

print(answer)
print(usage.prompt_tokens, usage.completion_tokens, usage.total_tokens)
```

这里的 `[0]` 表示取第一个候选；如果请求了多个候选，就要按自己的应用逻辑选择。

常看的响应字段：

- `id` 是这次响应的编号；`model` 表示服务实际返回的模型标识。
- `choices` 是候选回答列表。默认通常只生成一项；若请求多个候选，就需要按 `index` 选择。
- `choices[0].message` 是第一条候选消息；文字回答通常在 `message.content`。启用工具时，消息也可能带有工具调用，此时不能只读取文本。
- `finish_reason` 说明这条候选为什么结束。常见值有 `stop`（正常结束）、`length`（达到生成上限）、`tool_calls`（模型请求调用工具）和 `content_filter`。本章不执行工具，工具调用留到后续章节。
- `usage.prompt_tokens`、`completion_tokens`、`total_tokens` 分别表示输入、生成输出和总 token 数。较新模型的 `completion_tokens` 可能也包含推理 token，因此它不一定等同于屏幕上可见文字的 token 数。

当前示例代码用的是 Responses API，因此相近概念的字段名不同：Chat Completions 的 `messages` 对应 Responses 的 `input`；`prompt_tokens` / `completion_tokens` 对应 `input_tokens` / `output_tokens`；SDK 的 `response.output_text` 便于读取 Responses 的文本输出。两种 API 的响应结构并非一一对应：Chat Completions 的 `finish_reason` 不能简单替换成 Responses 的 `status`，而且 Responses 的 `output` 可以包含不同类型的输出项目。新项目可按 OpenAI 文档建议优先了解 Responses API；本节介绍 Chat Completions 是为了读懂它常见的请求和响应格式。

### DeepSeek 的思考模式字段

DeepSeek 的 Chat Completions 接口在 OpenAI-compatible 字段之外，增加了思考模式控制字段。请求可以这样写：

```python
completion = client.chat.completions.create(
    model="你的 DeepSeek 模型名称",
    messages=[{"role": "user", "content": "水为什么会结冰？"}],
    reasoning_effort="high",
    extra_body={"thinking": {"type": "enabled"}},
)
```

- `thinking.type` 是 DeepSeek 扩展字段，用 `enabled` 或 `disabled` 开启或关闭思考模式。使用 OpenAI Python SDK 时，通过 `extra_body` 传入该扩展字段。
- `reasoning_effort` 用来指定思考强度，例如 `low`、`high` 或 `max`。具体可用值和默认行为以所选模型的文档为准。
- DeepSeek 思考模式下，`temperature`、`presence_penalty` 和 `frequency_penalty` 不起作用；这和通用 Chat Completions 字段表中的参数说明不同，不能假设兼容接口对每种模型都采用相同语义。

开启思考模式后，Chat Completions 的响应消息可能同时包含思考内容和最终答复：

```json
{
  "choices": [
    {
      "message": {
        "role": "assistant",
        "reasoning_content": "服务返回的思考内容",
        "content": "水温降低时，水分子会排列成稳定的晶体结构，因此形成冰。"
      },
      "finish_reason": "stop"
    }
  ],
  "usage": {
    "completion_tokens_details": {
      "reasoning_tokens": 128
    }
  }
}
```

`reasoning_content` 是 DeepSeek 在 Chat Completions 协议中的思考内容字段；`content` 是面向用户的最终回答；`reasoning_tokens` 是用量中的思考 token 数。流式响应中，相应字段位于 `delta.reasoning_content` 和 `delta.content`。是否把思考内容展示给终端用户，应由应用单独决定；不要把它误当成最终答复。

多轮对话时，如果请求不带 `tools`，DeepSeek 文档说明后续请求不必回传 `reasoning_content`；如果请求带了 `tools`，则需在后续请求中原样保留此前 assistant 消息里的 `reasoning_content`，否则可能请求失败。本章尚未加入工具；等后续加入工具循环时，再把这类 provider 特定状态纳入消息历史。DeepSeek 的 Responses API 对应思考内容结构也不同，不要把这里的 `reasoning_content` 字段直接套用到另一种 API。

## 第二部分：对照代码分析与动手实现

### 1. 准备配置

需要安装并运行 Docker Desktop，或安装 Docker Engine 与 Docker Compose 插件。进入项目的 `code/` 目录，复制示例配置：

```bash
cd code
cp .env.example .env
```

编辑 `.env`，填写你可用的模型名称和 API Key：

```dotenv
OPENAI_MODEL=你可以使用的模型名称
OPENAI_API_KEY=你的密钥
```

如果使用兼容 OpenAI API 协议的服务，可以再填写它提供的 API 根地址：

```dotenv
OPENAI_BASE_URL=https://你的服务地址/v1
```

`.env` 已加入 `.gitignore`，不要把真实密钥提交到 Git，也不要把它贴进截图、聊天记录或日志。

### 2. 构建并启动容器

在 `code/` 目录执行：

```bash
docker compose up -d --build
```

Compose 会根据 `Dockerfile` 构建 Python 3.12 镜像，安装 `requirements.txt` 中的依赖，然后启动一个等待命令的容器。进入容器运行单轮示例：

```bash
docker compose exec agent python -m agent single
```

或进入多轮对话：

```bash
docker compose exec agent python -m agent chat
```

多轮模式下可以连续提问；输入 `/exit` 退出。结束后关闭容器：

```bash
docker compose down
```

### 3. 沿着代码看数据怎么走

项目结构如下：

```text
code/
├── agent/
│   ├── cli.py       # 读取终端输入、显示回答
│   └── llm.py       # 调用模型 API、整理响应和用量
├── Dockerfile
└── docker-compose.yml
```

`cli.py` 是一个入口。单轮模式把当前输入包装成一条 `user` 消息，调用 `chat_once` 一次。多轮模式用 `history` 列表保留当前终端会话的消息：

```python
history.append(Message(role="user", content=user_text))
reply = chat_once(history)
history.append(Message(role="assistant", content=reply.text))
```

`llm.py` 负责 API 细节。它从环境变量读取配置，调用 SDK，并把响应整理成 `ModelReply`。密钥只交给 SDK 做认证；日志不打印消息内容。

把 API 调用单独放进 `chat_once(messages)`，可以让不同入口复用它。未来加 HTTP 服务时，HTTP 路由可以校验请求、管理会话，然后调用这个函数；不需要把终端输入代码搬进路由里。长期运行的服务还需要在启动/关闭时管理客户端、给每个请求设置超时，并按会话隔离和持久化历史，这些属于后续章节的工作。

### 4. 动手观察与练习

运行多轮模式，先问“水为什么会结冰？”，再追问“那盐水呢？”。观察第二次 `model_request` 日志里的 `message_count` 和 `roles` 是否比第一次多，并注意每一轮的输入 token 通常会包含发送的上下文。

可以继续试试：

1. 在 `cli.py` 里给多轮会话加一个 `/reset` 命令，清空 `history`。
2. 把 `chat_once` 的返回用量和耗时做成更清晰的终端输出，但不要打印 API Key 或完整用户消息。
3. 想一想：如果两个用户同时访问未来的 HTTP 服务，为什么不能共用这里的 `history` 列表？

**本章验收：** 能在 Docker 容器中分别运行单轮和多轮对话；能指出消息列表如何进入模型请求、文本和用量如何从响应中取出；能解释多轮上下文由应用保存并传回，而不是这个命令行进程之外的“聊天记忆”。

## 下一章

现在，后端请求和回答已经看得见了。但每轮请求里只有用户的问题，助手没有稳定的角色，也没有项目边界。下一章会加入 system prompt，写清楚这个项目助手是谁、该遵守哪些规则，以及这些规则与用户本轮任务有什么不同。

## 参考

- [OpenAI 官方文档：Text generation](https://developers.openai.com/api/docs/guides/text) — Responses API、Python 调用、消息角色和响应文本说明。
- [OpenAI 官方文档：Chat Completions API](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create) — 请求字段、非流式响应、候选与用量字段。
- [DeepSeek 官方文档：Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/) — 思考模式开关、`reasoning_effort`、`reasoning_content` 和多轮处理方式。
- [DeepSeek 官方文档：Chat Completions API](https://api-docs.deepseek.com/api/create-chat-completion/) — DeepSeek Chat Completions 请求与响应字段。

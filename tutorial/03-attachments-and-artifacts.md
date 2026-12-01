# 第 3 章：附件与交付物——从聊天操作看到文件工具

上一章里，我们给助手写了一份工作守则。平时使用通用 AI 聊天工具时，用户可以把一份活动记录作为附件加入对话，再问：“哪场活动参加人数最多？材料费是多少？”也可以接着要求把答案整理成文件。

本章从一份活动记录开始，跟着“给材料、提问题、看回答、保存结果”这条常见流程，看看文件内容如何进入模型请求，以及生成的答案如何成为交付物。

## 第一部分：从常见聊天操作理解附件处理

### 1. 上传：文件先交给应用，不会自动进入模型

在有文件上传功能的 AI 聊天产品里，用户选中文件后，客户端会把文件字节交给产品后端。后端接收文件、检查大小和格式，并将它保存在受控位置。此时产品知道有一份附件，模型还没有读到正文。不同产品的实现细节不同；这里讲的是常见的前后端职责。

对话里显示文件名，不代表模型已经拿到文件正文。模型不能因为看见了 `weekend-events.md` 这个名字，就访问用户电脑或产品服务器上的任意路径。产品后端必须明确读取文件内容，再把内容放进模型请求；或者给模型一个受限的读取工具。

本章提供的材料已经放在 `code/inputs/`。运行命令时传入文件名，程序会从这个目录读取它。

### 2. 提问：应用组装模型能看到的输入

用户在通用 AI 聊天里输入“哪场活动参加人数最多？”并发送后，产品会把问题以及已附加文件的引用交给后端。后端根据附件引用找到文件，再决定要把什么内容交给模型。

最直接的办法是把整份短材料读出来，与用户问题一起放进请求：

```text
材料：周末活动记录……
用户问题：哪场活动参加人数最多？
```

这适合小而短、已明确选中的单份材料。材料越长，传入内容越多；如果用户有几十份文件，每个问题都附上全部正文，会增加请求长度和等待，也会让模型更难找到相关部分。

另一种办法是把问题和 `read_file(path)` 工具交给模型。模型根据问题决定是否读取材料，并在调用参数中给出路径；应用检查路径后读取文件，再把内容交回模型。

### 为什么让模型自主决定要不要调用工具？

如果应用对每个问题都无条件读取所有附件，简单问题也会付出读取和传输成本；如果应用把每种可能的问题都写成固定分支，遇到新问法就要继续补代码。让模型根据当前问题决定是否需要读取材料，可以把“何时使用能力”的判断交给最了解当前语义的部分：

| 用户的问题 | 可能的选择 | 原因 |
|---|---|---|
| “你能帮我做什么？” | 不读附件，直接回答 | 答案不依赖这份活动记录 |
| “哪场活动参加人数最多？” | 读取相关附件内容 | 需要比较材料中的人数 |
| “材料费最高和最低的活动相差多少？” | 读取材料并计算 | 需要从材料取数后进行比较 |
| “这份记录有没有写场地费用？” | 读取材料 | 需要确认材料是否提到该信息 |

这样模型可以针对任务选择是否取资料、取什么资料，再根据工具结果回答。这是“自主决定”的价值：应用不必把每份材料、每项能力都无条件塞进每次请求，也不必为每一种自然语言问法写单独流程。

自主决定只指模型可以提出“要不要用哪项已提供的能力”，不代表它能直接读磁盘或绕过权限。应用仍负责限制路径、校验参数、执行读写并记录过程。模型也可能漏掉该读材料的情况，所以指令要要求它在缺少依据时读取来源或说明不知道；重要答复仍要检查证据。

接下来按一次真实调用的顺序，看工具说明、模型请求、程序执行和结果回传。

### 3. 查看答案：产品展示模型生成的回答

模型处理完问题后，AI 产品的后端会收到最终回答，并把它显示在当前对话中。若中间需要读取附件，后端会先执行读取并把结果交回模型；模型据此生成回答后，产品再把回答呈现给用户。工具调用和读取结果属于处理过程，产品可以展示进度，也可以只展示最终回答。

### 4. 保存或下载：交付物是应用创建的文件

用户在通用 AI 产品里要求“把答案保存成文件”时，产品可以让后端在受控目录创建文件，并返回下载链接或交付物编号。另一种做法是后端收到模型响应后自动保存，再把文件交给用户。

模型输出不会凭空出现在用户下载目录。应用要负责生成文件并限制写入位置。本教程把输出目录固定为 `artifacts/`；模型通过 `write_file(path, content)` 自己给文件命名，例如把答案写到 `artifacts/answer.md`。如果要生成多个文件，就用不同文件名多次调用同一个工具。用户需要查看时到 `artifacts/` 中取。

### 从用户操作到后端处理

```text
用户附加文件 ─上传请求─> 产品校验并保存附件
用户提交问题 ─────────> 产品把问题、附件路径和工具定义发给模型
                              │
                         模型请求读取文件
                              ↓
                         产品执行读取并回传结果 ───> 模型生成答案 ───> 用户查看
用户要求保存 ─────────> 模型请求写入文件 ────────> 产品写入 artifacts/
```

下面用 Chat Completions 的实际请求和响应，逐步看这条流程怎样实现。

### 工具调用怎样完成一轮往返

#### 1. 先写工具说明书

模型不知道 Python 函数，也不能靠函数名猜它能做什么。我们先给每个工具写一份说明书，告诉模型工具叫什么、用途是什么、调用时要提供哪些参数。本章先定义 `read_file` 和 `write_file`：

```python
# `agent/tools/files.py`
TOOL_DEFINITIONS = [
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "读取 /workspace 下的 UTF-8 文本文件；path 使用相对路径。",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "将文本写到 /workspace/artifacts/ 下；path 必须以 artifacts/ 开头。",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
                "additionalProperties": False,
            },
            "strict": True,
        },
    },
]
```

`TOOL_DEFINITIONS` 保存文件工具的两份说明书。每份说明书里的字段含义如下：

| 字段 | 含义 | 为什么需要 |
|---|---|---|
| 外层 `type` | 声明这是一个函数工具 | API 据此把定义按可调用函数处理 |
| `function` | 包含函数名称、用途说明、参数规则和严格模式设置 | 将一项工具的定义集中在一起 |
| `function.name` | 工具名称 | 模型用它选择要请求的能力；程序也用它分发到对应函数 |
| `function.description` | 用自然语言说明工具能做什么、何时使用和路径限制 | 帮模型判断这次问题要不要调用，以及选哪个工具 |
| `function.parameters` | 用 JSON Schema 描述参数对象 | 让模型知道调用时要提供什么字段和类型 |
| `function.parameters.type` | 参数整体是 JSON 对象 | 工具调用的参数按对象解析 |
| `function.parameters.properties` | 列出参数名称及类型 | `read_file` 要 `path`；`write_file` 要 `path` 和 `content` |
| `function.parameters.required` | 指定必填参数 | 防止缺少路径或写入内容，程序也会再次校验 |
| `function.parameters.additionalProperties` | 是否允许 schema 未声明的字段 | 设为 `False`，避免模型附带程序不认识的参数 |
| `function.strict` | 要求模型按 schema 生成参数 | 减少字段缺失、类型错误；程序仍须检查路径和权限 |

例如，`read_file` 的参数必须是一个对象，里面有字符串 `path`；`write_file` 还要求字符串 `content`。说明书只规定模型应该按什么格式提出请求，不会读取或写入文件。

#### 2. 把工具说明书和对话一起传给模型

`agent.py` 把对话和工具定义交给 `llm.py`：

```python
completion = create_chat_completion(
    request_messages,
    tools=TOOL_DEFINITIONS,
)
```

`llm.py` 不知道这些工具是什么，只负责把收到的请求参数转给 Chat Completions API：

```python
completion = _client().chat.completions.create(
    model=model,
    messages=list(messages),
    **request_options,
)
```

`request_options` 中包含 `tools=TOOL_DEFINITIONS`，因此两个定义会作为 API 请求的顶层 `tools` 数组发送。它们既不放在 system prompt 里，也不拼到 user message 后面。请求的 `messages` 另有分工：system 消息包含工作守则和附件路径，user 消息包含用户的问题。此时模型只知道路径，文件正文还没有读取。

传给 SDK 的三个顶层参数是 `model`、`messages` 和 `tools`；其中 `tools` 的值就是刚才定义的两个对象组成的数组：

```python
api_params = {
    "model": model,
    "messages": request_messages,
    "tools": TOOL_DEFINITIONS,
}
```

`tools` 数组在 API 请求顶层，数组元素就是上面写好的 `read_file` 和 `write_file` 说明书。`agent/tools/registry.py` 汇总工具定义，并把模型返回的工具名分发给对应实现。

代码没有设置 `tool_choice`，所以模型可以直接回答，也可以决定请求一个或多个工具。`strict: true` 约束调用参数符合 schema；它不检查文件是否存在，也不检查路径是否安全，这些由程序完成。

#### 3. 模型决定调用时，会返回什么？

例如模型判断“哪场活动参加人数最多？”需要读取附件，Chat Completions 会在 `choices[0].message.tool_calls` 中返回调用信息：

```json
{
  "id": "chatcmpl-...",
  "choices": [{
    "message": {
      "role": "assistant",
      "content": null,
      "tool_calls": [{
        "id": "call_read_01",
        "type": "function",
        "function": {
          "name": "read_file",
          "arguments": "{\"path\":\"inputs/weekend-events.md\"}"
        }
      }]
    },
    "finish_reason": "tool_calls"
  }]
}
```

响应里的 `function.name` 是模型选中的工具，`function.arguments` 是这次调用的参数。这里 `arguments` 是 JSON 字符串，例如解析后得到 `{"path": "inputs/weekend-events.md"}`。`finish_reason: "tool_calls"` 表示模型这次响应提出了工具调用。

模型根据请求生成输出 token；Chat Completions 把工具调用作为 `tool_calls` 数据返回给程序。这个数据表示模型想调用什么、参数是什么，不是函数执行结果。模型没有读取文件，也没有运行 Python 函数；接下来由 `agent.py` 解析调用信息，并把它交给工具注册表运行。

#### 4. 程序运行对应的 Python 工具

`agent.py` 解析 `function.name` 和 `function.arguments`，再调用 `agent/tools/registry.py` 中的分发函数：

```python
arguments = json.loads(call.function.arguments)
result = execute_tool(call.function.name, arguments)
tool_message = {
    "role": "tool",
    "tool_call_id": call.id,
    "content": result,
}
```

`registry.py` 根据名称找到 `agent/tools/files.py` 中对应的 Python 实现：`read_file` 检查路径、打开文件并读取文本；`write_file` 检查路径并写入文本。工具实现把结果编码成字符串，交回 `agent.py`。因此，模型给出的是“请调用什么、参数是什么”，真正读写文件的是程序代码。

#### 5. 把工具结果接回模型

程序把模型的 assistant 调用消息和工具结果消息都追加到 `messages`。第一条保留模型提出的调用，第二条用原 `tool_call_id` 对应执行结果：

```json
[
  {
    "role": "assistant",
    "content": null,
    "tool_calls": [{
      "id": "call_read_01",
      "type": "function",
      "function": {
        "name": "read_file",
        "arguments": "{\"path\":\"inputs/weekend-events.md\"}"
      }
    }]
  },
  {
    "role": "tool",
    "tool_call_id": "call_read_01",
    "content": "{\"path\":\"inputs/weekend-events.md\",\"content\":\"……文件正文……\"}"
  }
]
```

`tool_call_id` 把工具结果和原调用配对；`content` 是程序返回的字符串。本例中，读取成功会返回路径和文件正文，写入成功会返回路径和 `written: true`，出错则返回 `error`。`agent.py` 将包含这两条消息的完整 `messages` 和工具定义再次交给 `llm.py` 发送。模型读到文件正文后生成回答；如果用户要求保存，它也可以再请求 `write_file`，程序执行后再次把结果发回。这个“模型请求—程序执行—结果回传”的循环会持续到模型给出最终回答，代码最多允许 8 轮工具调用。

没有待执行的工具时，最终回答位于 `choices[0].message.content`，通常 `finish_reason` 为 `stop`。

#### `agent/tools/files.py` 负责文件工具

工具说明书和具体文件操作放在 `agent/tools/files.py`。工具协议说明“模型能请求什么”，Python 函数决定“请求实际做什么”。

- `_workspace_path(path)` 拒绝绝对路径和 `..`，解析符号链接后的真实路径，并确认仍在 `/workspace/` 内。
- `read_file(path)` 确认目标是文件、大小不超过 1 MB、内容是 UTF-8，然后返回正文。它能读取 workspace 中不同位置的文本文件，包括 `inputs/` 和项目文件。
- `write_file(path, content)` 还会额外确认路径位于 `/workspace/artifacts/`，限制内容大小为 1 MB，创建需要的子目录并写入文本。它允许 Markdown、CSV 等文本内容，不会覆盖 workspace 外的文件。
- `execute_tool(name, arguments)` 在 `agent/tools/registry.py` 中根据工具名找到对应实现，检查参数并把成功结果或错误编码成字符串交回 `agent.py`。

所以模型可以提出读写请求，但不能直接访问磁盘：每个请求都要经过文件工具实现中的路径校验和具体函数执行。

字段定义和调用循环对应 OpenAI 的 [Function calling 文档](https://developers.openai.com/api/docs/guides/function-calling)。

## 第二部分：对照代码分析与动手实现

### 1. 代码结构

```text
code/agent/
├── agent.py          # 组织模型调用、工具执行和结果回传
├── llm.py            # 只负责 Chat Completions API 请求
├── cli.py            # single/chat 命令行入口
└── tools/
    ├── files.py      # 文件工具说明书和 Python 实现
    └── registry.py   # 汇总工具定义并按名称分发
```

`llm.py` 不包含文件工具的定义或执行逻辑，只接收消息和 API 参数并返回模型响应。普通模式下，`agent.py` 把注册好的工具定义交给模型、读取模型提出的调用、交给工具注册表执行，再把结果接回模型；`--disable-tools` 模式则调用 `chat_text_only()`，不向 API 发送工具定义或自动执行工具，由用户把工具清单和每一步结果写进对话。新增工具时，在对应模块编写说明书和实现，再登记到 `tools/registry.py`。

### 2. 启动并查看 workspace

在 `code/` 目录启动容器。Dockerfile 会在镜像中创建 `/workspace/artifacts/`：

```bash
docker compose up -d --build
```

输入文件由 `code/inputs/` 只读挂载到容器的 `/workspace/inputs/`。产物直接写入容器自己的 `/workspace/artifacts/`，不映射到宿主机；可以用下面的命令查看容器内文件：

```bash
docker compose exec agent python -c "from pathlib import Path; print('\\n'.join(str(p) for p in Path('/workspace').rglob('*') if p.is_file()))"
```

### 3. 用同一任务比较两种工具使用方式

`--attachments` 后可以接一个或多个路径，路径之间用空格分开，不要加逗号。当前示例只传一份材料；有多份文件时，先把它们放在 `code/inputs/` 下，再把路径接在同一个参数后面。CLI 用 `nargs="+"` 收集这些路径，每条路径都相对于 `/workspace/`。

两种方式都处理同一个任务：读取活动记录，找出参加人数最多的活动，并把答案保存成文件。

#### 自动工具模式

启动多轮对话：

```bash
docker compose exec agent python -m agent chat --attachments inputs/weekend-events.md
```

输入：

```text
根据附件，找出参加人数最多的活动，并把答案保存为 attendance-auto.md。
```

模型通过 API 的 `tools` 参数请求 `read_file` 和 `write_file`；`agent.py` 自动执行这两个工具，并把执行结果交回模型。回答结束后，查看产物：

```bash
docker compose exec agent python -c "from pathlib import Path; print(Path('/workspace/artifacts/attendance-auto.md').read_text())"
```

#### 提示词模拟模式：禁用 Agent 工具

重新启动一个对话，并加上 `--disable-tools`：

```bash
docker compose exec agent python -m agent chat --disable-tools --attachments inputs/weekend-events.md
```

这个模式不向 API 发送 `tools` 参数。可以把多行 prompt 一次粘贴到终端，按一次回车发送；第一轮由用户在 prompt 里写清任务、工具清单和输出要求：

```text
任务：根据附件，找出参加人数最多的活动，并把答案保存为 attendance-prompt.md。
可用工具：
- read_file(path)：读取指定路径的文本文件。
- write_file(path, content)：把内容写到 artifacts/ 下指定路径。
每次只决定下一步。需要工具时只返回一个 JSON 对象，格式为 {"tool":"工具名","arguments":{...}}；任务完成时返回答案，不再请求工具。
```

模型会以普通文本返回下一步，例如：

```json
{"tool":"read_file","arguments":{"path":"inputs/weekend-events.md"}}
```

用户根据参数手动运行读取操作。在另一个终端运行下面的命令，生成一行 JSON 结果：

```bash
docker compose exec agent python -c "import json; from agent.tools.files import read_file; p='inputs/weekend-events.md'; print(json.dumps({'path': p, 'content': read_file(p)}, ensure_ascii=False))"
```

回到 `chat`，把命令输出作为下一条普通用户消息发给模型。第一轮的任务和工具清单仍在对话历史中，不用重复输入：

```text
上一步工具运行结果：<粘贴刚才输出的一行 JSON>
请根据前面给出的任务和工具清单决定下一步，只返回一个工具调用 JSON 或最终答案。
```

模型接下来应请求 `write_file`，并在 `arguments` 中给出文件路径和内容。用户按返回参数在另一个终端手动运行写入函数：

```bash
docker compose exec agent python
```

```python
from agent.tools.files import write_file
print(write_file("artifacts/attendance-prompt.md", "把模型返回的 content 放在这里"))
```

把函数输出作为下一条普通用户消息中的“上一步工具运行结果”发给模型。任务和工具清单仍保留在对话历史里：

```text
上一步工具运行结果：{"path":"artifacts/attendance-prompt.md","written":true}
请根据前面给出的任务和工具清单给出最终答复。
```

模型读到写入结果后给出最终答复。继续查看文件：

```bash
docker compose exec agent python -c "from pathlib import Path; print(Path('/workspace/artifacts/attendance-prompt.md').read_text())"
```

对比两次运行：自动模式由 API 的工具调用结构和程序执行器完成往返；提示词模式中，工具清单只是用户消息里的文字，模型用普通文本提出下一步，用户手动运行后再把结果作为下一轮用户消息发回。`--attachments` 可在两种模式中接收多个空格分隔的相对路径。

**本章验收：** 能说明工具定义怎样进入 API 请求，模型返回的调用为何不会自动执行；能用提示词模式逐轮输入任务、工具清单和执行结果；能对比自动模式与提示词模式，并在 workspace 中找到输出文件。

## 下一章

现在 Agent 能按需读写文件。下一章把工具循环扩展到搜索和计算等动作，并观察模型如何串联“行动—结果—下一步”。

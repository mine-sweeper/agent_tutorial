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

自主决定只指模型可以提出“要不要用哪项已提供的能力”，不代表它能直接读磁盘或绕过权限。应用仍负责限制路径、校验参数、执行读写并记录过程。模型也可能漏掉该读材料的情况，所以指令要要求它在缺少依据时读取来源或说明不知道；重要答复仍要检查证据。本章的两组实验会展示这个工具调用循环。

先用一个短文件观察材料怎样进入模型请求，再比较“只回答”和“回答并保存”两种任务中模型的工具选择。

### 3. 查看答案：Agent 收到模型响应并显示回答

这里的“Agent 程序”指运行在容器里的教程代码：`llm.py` 调用模型 API 并接收响应，`cli.py` 再把最终回答打印到终端。模型服务返回的是数据，终端里看到的回答由这段程序显示。

如果模型返回 `read_file` 或 `write_file` 调用，`llm.py` 会把请求交给 `files.py` 执行，再把工具结果发回模型。模型根据结果继续生成，直到返回最终回答。程序日志记录响应编号、状态、用量和工具调用路径，便于追踪过程；不记录 API Key 或整份附件正文。

### 4. 保存或下载：交付物是应用创建的文件

用户在通用 AI 产品里要求“把答案保存成文件”时，产品可以让后端在受控目录创建文件，并返回下载链接或交付物编号。另一种做法是后端收到模型响应后自动保存，再把文件交给用户。

模型输出不会凭空出现在用户下载目录。应用要负责生成文件并限制写入位置。本教程把输出目录固定为 `artifacts/`；模型通过 `write_file(path, content)` 自己给文件命名，例如把答案写到 `artifacts/answer.md`。如果要生成多个文件，就用不同文件名多次调用同一个工具。用户需要查看时到 `artifacts/` 中取。

### 从用户操作到后端处理

```text
用户附加文件 ─上传请求─> 产品校验并保存附件
用户提交问题 ─消息请求─> 产品读取附件并组装模型输入
                         └────────> 模型返回答案
用户查看答案 <─产品响应───────────┘
用户请求保存 ─导出请求─> 产品用 write_file 写入 artifacts/ 下的文件
```

用工具时，程序把问题和工具说明发给模型；模型按需提出读取请求；程序校验并读取文件；再把工具结果交回模型形成答案。本章代码会跑通这条流程。

### 文件工具协议：模型怎样知道读什么、写到哪里？

本教程先约定两个通用文件工具：

- `read_file(path)`：读取工作区里的文本文件。`path` 是相对 `/workspace/` 的路径，例如 `inputs/weekend-events.md`。用户问题或应用提供给模型的上下文中要包含这个路径；模型据此决定是否调用，以及读取哪个文件。
- `write_file(path, content)`：把文本写到 `artifacts/` 下的指定相对路径。本章示例答案可命名为 `artifacts/answer.md`；模型也可以按内容命名，并多次调用来写多份产物。工具可写不同文本格式，不限定为 Markdown。后续写代码、报告或其他交付文件仍使用这个工具。

### 工具定义里的字段分别做什么？

`llm.py` 用下面这次调用把请求发给 Responses API：

```python
response = _client().responses.create(
    model=model,
    instructions=system_prompt,
    input=model_input,
    tools=FILE_TOOLS,
)
```

SDK 会把它们作为 API 请求中的不同字段发送，大致结构如下：

```json
{
  "model": "模型名称",
  "instructions": "system prompt 内容\n本轮可用附件：\n- inputs/weekend-events.md",
  "input": [
    {"role": "user", "content": "哪场活动参加人数最多？"}
  ],
  "tools": [
    {
      "type": "function",
      "name": "read_file",
      "description": "读取 /workspace 下的 UTF-8 文本文件；path 使用相对路径。",
      "parameters": {
        "type": "object",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
        "additionalProperties": false
      },
      "strict": true
    },
    {
      "type": "function",
      "name": "write_file",
      "description": "将文本写到 /workspace/artifacts/ 下；path 必须以 artifacts/ 开头。",
      "parameters": {
        "type": "object",
        "properties": {
          "path": {"type": "string"},
          "content": {"type": "string"}
        },
        "required": ["path", "content"],
        "additionalProperties": false
      },
      "strict": true
    }
  ]
}
```

注意这三处的分工：工具定义放在顶层 `tools` 字段，既不在 system prompt 里，也不在 user message 里；用户问题放在 `input`；`--attachments` 给出的路径由 `chat_once()` 追加到 `system_prompt`，再通过 `instructions` 发送。因此模型从指令中知道可用文件路径，从 `tools` 中知道怎样请求读取或写入。

下面是放进 `tools` 数组的两个函数定义。模型请求里会同时收到它们：

```json
{
  "type": "function",
  "name": "read_file",
  "description": "读取 /workspace 下的 UTF-8 文本文件；path 使用相对路径。",
  "parameters": {
    "type": "object",
    "properties": {"path": {"type": "string"}},
    "required": ["path"],
    "additionalProperties": false
  },
  "strict": true
}
```

```json
{
  "type": "function",
  "name": "write_file",
  "description": "将文本写到 /workspace/artifacts/ 下；path 必须以 artifacts/ 开头。",
  "parameters": {
    "type": "object",
    "properties": {
      "path": {"type": "string"},
      "content": {"type": "string"}
    },
    "required": ["path", "content"],
    "additionalProperties": false
  },
  "strict": true
}
```

| 字段 | 含义 | 为什么需要 |
|---|---|---|
| `type` | 声明这是一个函数工具 | API 据此把定义按可调用函数处理 |
| `name` | 工具名称 | 模型用它选择要请求的能力；程序也用它分发到对应函数 |
| `description` | 用自然语言说明工具能做什么、何时使用和路径限制 | 帮模型判断这次问题要不要调用，以及选哪个工具 |
| `parameters` | 用 JSON Schema 描述参数对象 | 让模型知道调用时要提供什么字段和类型 |
| `parameters.type` | 参数整体是 JSON 对象 | 工具调用的参数按对象解析 |
| `properties` | 列出可用参数及类型 | `read_file` 要 `path`；`write_file` 要 `path` 和 `content` |
| `required` | 指定必填参数 | 防止缺少路径或写入内容，程序也会再次校验 |
| `additionalProperties` | 是否允许 schema 未声明的字段 | 设为 `false`，避免模型附带程序不认识的参数 |
| `strict` | 要求模型按 schema 生成参数 | 减少字段缺失、类型错误；程序仍须检查路径和权限 |

这里程序把两个工具都交给模型，但没有强迫它调用。模型会看用户的问题自己判断：只要求回答时，读取材料后直接回复；明确要求保存时，再调用写文件工具。`strict: true` 只保证调用参数符合上面的格式，例如 `path` 和 `content` 是字符串；它不会替程序确认文件存在，也不会判断这个路径能不能访问。实际路径检查由 `files.py` 完成。

以 `read_file` 为例，`path` 是必填字符串，比如 `inputs/weekend-events.md`。`write_file` 的 `path` 由模型根据用户给的文件名填写，`content` 是要写入的完整文本。定义里的 `parameters` 是调用前交给模型的参数规则；调用结果里的 `arguments` 是模型按规则生成的一次具体参数值。描述里告诉模型“什么时候用”，schema 告诉它“参数长什么样”；这两部分作用不同，不能只给函数名。

例如用户问“根据附件，哪场活动参加人数最多？”，CLI 的 `--attachments` 会把 `inputs/weekend-events.md` 这条可用路径告诉模型。模型决定读取时会返回类似下面的工具调用。这里列出代码实际使用的字段，省略了响应编号等外层元数据。注意，`arguments` 的值本身是一个 JSON 字符串：

```json
{
  "type": "function_call",
  "call_id": "call_read_01",
  "name": "read_file",
  "arguments": "{\"path\":\"inputs/weekend-events.md\"}"
}
```

如果用户没要求保存，模型读完材料后直接给出回答，不应调用 `write_file`。用户要求“保存为 attendance-answer.md”时，模型会再返回 `name` 为 `write_file` 的调用，参数包括 `path: "artifacts/attendance-answer.md"` 和答案正文。用户要求多个产物时，可以返回多次 `write_file` 调用，路径各不相同。

### 模型提出调用后，程序怎么接手？

模型提出的是调用请求，不是已经执行的 Python 函数。`llm.py` 遍历 Responses API 返回的 `output`，找到 `type == "function_call"` 的项目，读取 `name`，用 JSON 解析 `arguments`，再交给 `files.py` 的 `execute_file_tool()`。代码核心就是：

```python
arguments = json.loads(call.arguments)
result = execute_file_tool(call.name, arguments)
tool_output = {
    "type": "function_call_output",
    "call_id": call.call_id,
    "output": result,
}
```

程序执行后，按原来的 `call_id` 把结果回传：

```json
{
  "type": "function_call_output",
  "call_id": "call_read_01",
  "output": "{\"path\":\"inputs/weekend-events.md\",\"content\":\"……文件正文……\"}"
}
```

`call_id` 把结果和对应的调用配对；`output` 是工具返回的字符串。本例把它编码成 JSON：读取成功时带回路径和正文，写入成功时带回路径和 `written: true`，出错时带回 `error`。`llm.py` 使用 `previous_response_id` 把工具结果接回刚才的模型响应，模型可以继续调用工具，或结束并给出最终文本。代码最多允许 8 轮，防止模型陷入反复调用。

### `files.py` 负责执行文件操作

工具定义在 `llm.py`，具体文件操作在 `files.py`。两者分开后，模型协议说明“能请求什么”，Python 函数决定“请求实际做什么”。

- `_workspace_path(path)` 拒绝绝对路径和 `..`，解析符号链接后的真实路径，并确认仍在 `/workspace/` 内。
- `read_file(path)` 确认目标是文件、大小不超过 1 MB、内容是 UTF-8，然后返回正文。它能读取 workspace 中不同位置的文本文件，包括 `inputs/` 和项目文件。
- `write_file(path, content)` 还会额外确认路径位于 `/workspace/artifacts/`，限制内容大小为 1 MB，创建需要的子目录并写入文本。它允许 Markdown、CSV 等文本内容，不会覆盖 workspace 外的文件。
- `execute_file_tool(name, arguments)` 根据工具名调用上面两个函数，检查参数类型，并把成功结果或错误编码为 JSON 字符串交回 `llm.py`。

所以模型可以提出读写请求，但不能直接访问磁盘：每个请求都要经过 `files.py` 的路径校验和具体函数执行。

字段定义和调用循环对应 OpenAI 的 [Function calling 文档](https://developers.openai.com/api/docs/guides/function-calling)。

## 第二部分：对照代码做两组实验

### 1. 输入材料和查看 workspace

材料文件已经放在 `code/inputs/weekend-events.md`。Compose 将 `code/inputs/` 挂载到容器的 `/workspace/inputs/`，只读；`code/artifacts/` 挂载到 `/workspace/artifacts/`，可写。这样模型读写都落在 Agent 的 workspace 内。

在仓库的 `code/` 目录，沿用前两章配置好的 `.env`，创建产物目录并启动容器：

```bash
mkdir -p artifacts
docker compose up -d --build
```

用容器里的 Python 列出 workspace 文件，确认输入路径和产物路径：

```bash
docker compose exec agent python -c "from pathlib import Path; print('\\n'.join(str(p) for p in Path('/workspace').rglob('*') if p.is_file()))"
```

检查输入文件内容和产物目录：

```bash
docker compose exec agent python -c "from pathlib import Path; print(Path('/workspace/inputs/weekend-events.md').read_text())"
docker compose exec agent python -c "from pathlib import Path; p=Path('/workspace/artifacts'); print([str(x) for x in p.rglob('*') if x.is_file()])"
```

### 2. 实验一：只回答，不指定输出文件

运行：

```bash
docker compose exec agent python -m agent single --attachments inputs/weekend-events.md
```

在提示符后输入：

```text
哪场活动参加人数最多？材料费是多少？
```

预期模型调用 `read_file` 获取材料，然后直接在终端回答；因为用户没有要求保存，不应调用 `write_file`，`/workspace/artifacts/` 也不应出现新文件。终端会显示本轮工具调用名称，日志也会记录 `tool_call`。用上一节的 workspace 查看命令确认目录为空。

### 3. 实验二：指定输出文件名

再次运行同一命令：

```bash
docker compose exec agent python -m agent single --attachments inputs/weekend-events.md
```

输入明确要求保存的问题：

```text
哪场活动参加人数最多？材料费是多少？请把答案保存为 attendance-answer.md。
```

预期模型先调用 `read_file`，再调用 `write_file`，路径为 `artifacts/attendance-answer.md`。模型选择文件名，程序把写入范围限制在 `artifacts/`。终端会显示 `read_file` 和 `write_file` 两种调用；随后查看文件：

```bash
docker compose exec agent python -c "from pathlib import Path; print(Path('/workspace/artifacts/attendance-answer.md').read_text())"
```

如果要求同时保存摘要和明细，模型可以调用两次 `write_file`，例如写到 `artifacts/summary.md` 和 `artifacts/details.csv`。文件名由模型按用户要求或内容选择；同名文件会被覆盖，本章的实验使用新文件名避免覆盖。

### 4. 对照 CLI 与工具代码

`single` 读取一条终端输入，`chat` 持续读取多轮输入；两个命令都接受 `--attachments`，可以列出一个或多个相对路径：

```bash
docker compose exec agent python -m agent chat --attachments inputs/weekend-events.md
```

CLI 把附件路径清单放入模型指令。`llm.py` 将 `read_file` 和 `write_file` 的 JSON Schema 交给 Responses API；模型返回 `function_call` 后，程序在 `files.py` 中校验并执行，再用原调用 ID 回传 `function_call_output`。模型可继续调用工具，直到给出最终答复。最多执行 8 轮工具调用，避免无限循环。

API Key 留在 `llm.py` 所在的程序进程，不放进工具参数或文件内容。

`chat` 中，历史问答留在当前终端会话；附件清单在每轮请求中继续提供。退出命令后，内存中的对话历史结束；输入和产物仍保存在挂载目录中。

### 本章验收

能解释模型为什么先读附件再回答；能通过工具调用记录区分两组实验；不要求保存时只看到直接答复，没有新文件；指定文件名时看到 `write_file` 调用，并能从 `/workspace/artifacts/` 读取结果；还能通过 workspace 查看命令确认输入和输出都位于预期位置。

## 下一章

现在 Agent 能按需读写文件。下一章把工具循环扩展到搜索和计算等动作，并观察模型如何串联“行动—结果—下一步”。

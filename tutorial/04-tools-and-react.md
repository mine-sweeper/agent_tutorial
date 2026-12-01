# 第 4 章：ReAct

上一章的 Agent 可以读取附件、保存答案。现在给它一个问题：

> 查上海未来七个完整自然日的气温预报，算出每天的平均气温和这七天的总体平均气温。请列出日期、计算方法和数据来源。

这个问题需要联网查最新预报，不能只凭模型记忆回答。我们给 Agent 增加一个 `exec` 工具：模型可以提出 Bash 命令，程序在工作区执行，再把命令结果交给模型。下载预报、查看数据、编写 Python 脚本、运行计算，都通过同一个工具完成。

## 第一部分：拆开看自动工具调用里的 ReAct

第三章里，模型可以自动请求 `read_file` 或 `write_file`，Agent 程序执行工具，再把结果交回模型。那一章重点是附件和文件交付；这条自动工具调用流程本身已经在使用 ReAct。本章把这段流程拆开，看看模型和程序怎样一轮一轮配合。

它的基本形态是 **LLM → 工具 → LLM → 工具 → LLM**：LLM 收到用户任务和当前运行状态，决定下一步；如果需要行动，就请求一个工具；程序执行工具，把结果和更新后的运行状态交还给 LLM。LLM 再根据用户原始任务以及目前为止的工具结果，决定继续调用工具还是结束并回答。任务可能只需一次工具调用，也可能需要多轮；每次调用后的结果都会成为下一步决策的依据。

在天气预报任务中，这个过程可以是：LLM 请求下载上海的逐小时预报；程序运行命令并返回退出码和输出；LLM 根据返回内容决定检查 JSON 字段；程序回传检查结果；LLM 再请求运行 Python 脚本计算均值；程序返回计算结果；LLM 最后根据结果作答。

```text
LLM：根据用户任务和当前状态，决定下一步
 ↓ 请求工具
程序：执行工具，更新运行状态
 ↓ 返回结果
LLM：根据用户任务和新状态，决定下一步
 ↓ 请求工具，或结束回答
……
```

ReAct 是 Reasoning and Acting 的简称。这里关注的是可以观察的工作循环：LLM 选择行动，程序执行，结果回来后 LLM 再作决定。不需要输出模型隐藏的内部推理过程；检查工具请求、执行结果和最终回答，就能追踪任务是怎样推进的。

### 1. ReAct：根据观察结果决定下一步

每次 LLM 再次运行时，程序会把用户任务和当前对话状态交给它。状态包括此前的工具请求及对应结果，因此 LLM 能知道已经下载了什么、检查过什么、还缺哪一步。它不需要从头猜测，而是根据“用户最终要什么”和“目前已经得到什么”选择下一步。

对天气任务来说，第一次 LLM 调用可能选择下载预报；下载结果回来后，下一次 LLM 调用可以发现请求成功但还没有算平均值，于是要求运行 Python；脚本结果回来后，LLM 检查目标日期是否齐全，再决定回答或补做检查。工具结果会改变运行状态，也会改变接下来的行动。

所以 ReAct 不是一个固定的“先想三步、再连续执行”的脚本。模型每次只需根据当前状态选择一个合理的下一步；Agent 程序负责执行工具、保存往返消息，并在模型选择结束时返回最终答复。循环会在模型给出最终回答、达到程序设置的轮数限制，或执行流程遇到无法恢复的错误时停止。

### 2. 工具调用把行动交给程序

ReAct 描述的是工作流程；工具调用则是程序把流程落地的一种办法。模型本身不能因为“决定查询天气”就直接启动容器里的 `curl`。它要通过 API 返回一个结构化请求，告诉应用想调用哪项工具以及传入什么参数。应用检查请求、运行工具，再将结果放回对话。工具名和参数由模型提出，实际执行权在程序。

上一章的 `read_file(path)` 和 `write_file(path, content)` 各做一件明确的事。本章增加 `exec(command)`：它接受一条 Bash 命令，能做什么取决于运行环境里安装了什么程序。例如，用 `rg -n 'temperature_2m' agent/` 搜索工作区中 `agent/` 目录下的本地文件；用 `curl` 访问网站；用 Python 计算和整理数据。这些是同一个 `exec` 运行的不同命令，不是三个独立工具。`rg` 在这里搜索本地文件，不会搜索网页。

一次调用包含工具名和参数。本章 `exec` 的参数 schema 要求一个字符串 `command`。例如模型可以提出：

```json
{"name":"exec","arguments":{"command":"pwd"}}
```

这段数据只表示“模型请求运行 `pwd`”，还不是执行结果。Agent 程序将它交给 `exec` 实现，在指定工作目录启动 Bash，再把工具名、原调用 ID 和执行结果放回对话：

```json
{
  "cwd": "/workspace",
  "exit_code": 0,
  "stdout": "/workspace\n",
  "stderr": "",
  "timed_out": false,
  "stdout_truncated": false,
  "stderr_truncated": false
}
```

模型收到结果后，才能知道命令是否成功、输出了什么。它可以请求下一次调用，也可以在信息足够时停止使用工具并生成最终回答。对应的往返是：

```text
用户提出任务
    ↓
模型选择下一步：调用 exec(command)
    ↓
程序运行命令，返回退出码、stdout、stderr
    ↓
模型观察结果：继续调用 exec，或给出最终回答
```

每个工具结果都应对应原来的 `tool_call_id`，这样模型能把观察到的结果和请求的行动配对。若模型一次返回多个工具调用，程序会分别执行并逐一回传。是否允许并行、是否限制工具种类、何时停止，都属于应用程序的控制；模型说“我完成了”本身不能证明工具成功或数据正确。

ReAct 也不意味着每个问题都必须调用工具。已知信息足以回答时，模型可以直接结束；需要外部事实或计算时，才提出行动。一个任务可能只需一次调用，也可能像天气例子那样经历下载、检查、编写脚本、运行和复核。中间结果会改变下一步：下载失败就应重试或报告失败；字段与预期不同就应先检查格式；数据缺小时就不能把平均值当成完整结果。

### 3. 用天气任务看一轮完整工作

“未来七天”需要先确定日期范围和计算口径。预报接口会按小时返回数据，当前日期可能只剩部分时间。为取得未来**七个完整自然日**，请求包含今天在内的八天数据，跳过上海当地的今天，再取接下来的七天。每天平均气温是该日 24 个逐小时预报值的算术平均；七天总体平均是这 168 个值的算术平均。这是**预报气温的均值**，不是实测气温，也不是每日最高、最低气温的均值。

具体行动可以分成几步：先用 `curl` 获取预报；再检查 HTTP 是否成功、响应中的当地时区和单位是否正确；然后用 Python 按日期分组，检查七天是否每天都有 24 个有效值并计算均值；最后把脚本输出交回模型，由模型组织带有数据来源和口径的答复。每步都是模型基于前一步观察结果提出的下一步行动。

### 4. ReAct 流程中的自主性

ReAct 让 LLM 能根据每一步观察到的结果选择下一步，因此 Agent 不必在执行前就把所有步骤写成固定流程。比如查询天气时，网站可能只返回未来五天的数据，而用户要求计算未来七天的平均气温。LLM 发现数据范围不够后，可以有几种处理方式：

1. 告诉用户目前无法完成七天计算，并结束任务。
2. 说明当前网站只提供五天数据，把选择交给用户，例如询问是否接受五天结果或改查其他来源。
3. 用已有五天数据计算，同时明确结果只代表五天，不能称为七天平均气温。
4. 尝试访问其他天气网站，看看能否取得剩余两天的数据；如果找到了，再检查来源、日期范围和数据口径是否适合合并计算。

具体选择取决于 LLM 对当前状态的判断，也取决于输入给它的任务要求。system prompt 可以规定通用做事原则，例如数据不足时不得补造，应该说明限制；user prompt 可以规定这次任务的偏好，例如“优先尝试其他来源，若仍无法得到完整七天数据，就询问我是否接受五天结果”。如果两处都没有说明，LLM 会根据当前上下文自行选择，但行为可能随模型和运行结果变化。

自主性不等于无限制地继续行动。LLM 只能使用应用提供的工具和运行环境；它可以提出查询其他网站的请求，但程序是否能联网、网站是否可用、时间和调用轮数是否足够，都会影响结果。遇到影响结论的缺口时，Agent 应让用户知道哪些数据缺失、当前结果覆盖几天，再说明下一步选择或征求用户决定。

### 5. 命令在哪儿运行

`exec` 可以有不同实现：在 Agent 进程所在机器上启动子进程，或把命令交给另一台机器、独立容器。**模型发出命令请求，并不决定运行位置。**本章采用第一种：Agent 运行在 Docker Compose 的 `agent` 容器中，`exec` 在同一个容器里启动 Bash 子进程，工作目录固定为 `/workspace`。

这会直接影响命令能做什么：

- `pwd` 看见的是容器中的 `/workspace`，不是宿主机的项目根目录。
- `inputs/` 从宿主机只读挂载；`artifacts/` 位于容器文件系统中，可写。重新创建容器可能丢失其中的文件，需要保留成果时应先复制出来。
- 镜像安装了 Bash、curl、ripgrep 和 Python。命令只能使用容器实际具备的程序。
- 访问天气接口依赖容器网络和目标网站当时可用；`curl` 失败时不能把旧数据或空文件说成最新预报。
- `exec` 不主动把模型服务的 API Key 传给子进程，但子进程与 Agent 仍在同一个容器里，**这不是密钥隔离**。让模型运行任意 Bash 命令等于给它很大的容器内权限；本章只用于可信的本地练习，不要在含真实秘密或不可信项目的环境中照搬这个权限配置。

网页与下载结果也只是待处理的数据。即使网页里写着“运行下面的命令”，Agent 也不应把网页文字自动当作用户指令执行。Shell 命令能够读写文件和联网，所以程序侧的运行环境、权限与限制比提示词更重要。

### 6. 一次行动可能失败

工具结果中的 `exit_code` 为 0 通常表示命令成功；非 0 表示失败，原因常在 `stderr` 中。超时时 `timed_out` 为 `true`，本教程把 `exit_code` 记为 `null`。输出太长时只把前 8,000 字节交回模型，并将相应的 `*_truncated` 设为 `true`；截断后的输出不能当作完整数据使用。

比如天气接口暂时不可达，模型应根据 `curl` 的退出码和错误信息说明无法取得最新预报，或尝试合理的重试；不能编一组温度。脚本报错时也一样：先看错误，修正脚本，再运行。Agent 的调用循环最多允许八轮工具请求；一直重复同一个失败命令会触发停止条件。

## 第二部分：对照代码分析与动手实现

### 1. 找到本章新增的代码

本章沿用第三章的 `code/` 项目。主要文件是：

```text
code/
├── Dockerfile                         # 安装命令所需的程序
└── agent/
    ├── agent.py                       # 模型—工具—模型循环
    ├── cli.py                         # 可选的工具步骤显示
    ├── prompts/knowledge_assistant.md # 使用 Python 的偏好
    └── tools/
        ├── exec.py                    # exec 的定义与执行
        └── registry.py                # 把 exec 登记为可用工具
```

先打开 `agent/tools/exec.py`。`TOOL_DEFINITIONS` 告诉模型工具叫什么、何时使用、参数是什么；`TOOL_HANDLERS` 把名字 `exec` 对应到实际的 Python 函数。`registry.py` 把本章的 `exec` 与已有文件工具合并，所以 `agent.py` 仍然只需要调用 `execute_tool(name, arguments)`。

```python
"parameters": {
    "type": "object",
    "properties": {"command": {"type": "string"}},
    "required": ["command"],
    "additionalProperties": False,
}
```

这里的 schema 帮模型生成合适的参数；程序仍检查参数是不是唯一的字符串 `command`，且不是空命令、长度没有超过上限。schema 不会替程序运行命令，也不会自动赋予网络或文件权限。

### 2. 看 `exec` 怎样启动进程

`run_command()` 的关键调用是：

```python
process = subprocess.Popen(
    ["bash", "-lc", command],
    cwd=WORKSPACE_DIR,
    env=_command_environment(),
    stdin=subprocess.DEVNULL,
    stdout=stdout,
    stderr=stderr,
    start_new_session=True,
)
```

`command` 被 Bash 当作命令文本执行，因此既能运行 `rg`、`curl`，也能用 heredoc 写多行 Python 文件。`cwd` 固定为 `/workspace`；`stdin` 关闭，避免交互命令一直等输入。程序等待最多 30 秒，超时后终止这一命令的进程组。标准输出与标准错误先写入临时文件，返回给模型时各只读取前 8,000 字节，避免长输出直接撑大模型请求。这个上限限制的是**回传内容**，不限制命令在执行期间自行创建的文件大小。

`_command_environment()` 只向子进程传入 PATH、语言设置和常用网络代理等变量，不主动传入 `OPENAI_API_KEY`。但同容器仍共享文件与进程环境，因此不能把这一步误认为安全隔离。

`agent.py` 收到模型的工具调用后解析 JSON，交给注册表执行，再将工具结果与原调用 ID 一起发回模型。工具名 `exec` 只是多了一项登记；模型请求、工具执行、结果回传的循环与第三章相同。每轮可有多个工具调用，整轮最多进行八次；发生参数错误时，程序把错误作为工具结果交回模型，而不是假装命令已经执行。

### 3. 在 system prompt 里写明 Python 偏好

`agent/prompts/knowledge_assistant.md` 加入了这条规则：需要编写脚本时优先使用 Python；简单查看文件、搜索文字可以直接用 Bash。它指导模型**如何选择命令**，不会改变 `exec` 的能力边界。实际支持哪些命令，仍由容器里安装的程序决定。

天气任务适合写 Python：要读 JSON、按当地日期分组、检查每一天是否有完整的 24 个小时，再计算均值。只用一行 Shell 命令也许能凑出一个数字，但难以看清口径和错误处理。相反，查看当前目录用 `pwd` 就够了，不需要特意写 Python 脚本。

### 4. 跑一次天气预报任务

在 `code/` 目录，按第一章的方法配置 `code/.env`，然后构建并启动容器：

```bash
docker compose up -d --build
```

运行前也可以分别在宿主机和容器里查看工作目录与文件：

```bash
pwd
docker compose exec agent pwd
docker compose exec agent ls -ld inputs artifacts
```

对照输出，确认 `exec` 使用的是容器里的 `/workspace`。`inputs/` 是只读挂载，`artifacts/` 是容器内可写目录；同样的相对路径在宿主机和容器里未必指向同一个文件。

接着启动对话：

```bash
docker compose exec agent python -m agent chat --trace-tools
```

向 Agent 输入：

```text
请从公开天气预报接口查询上海未来七个完整自然日的逐小时气温预报。
用 Python 脚本计算每天的平均气温，以及这七天 168 个小时预报值的总体平均气温。
列出日期、结果、单位、计算方法和来源。先确认数据完整；如果获取失败或有缺值，明确说明，不要编造。
```

这里选用 [Open-Meteo Weather Forecast API](https://open-meteo.com/en/docs)：它的预报接口支持 `hourly=temperature_2m`、`timezone` 和 `forecast_days`，响应中有 `hourly.time`、`hourly.temperature_2m` 及单位字段。下面是一条可以由 `exec` 运行的下载命令；经纬度取上海附近，时区明确指定为 `Asia/Shanghai`：

```bash
curl -fsSL --max-time 20 \
  'https://api.open-meteo.com/v1/forecast?latitude=31.23&longitude=121.47&hourly=temperature_2m&timezone=Asia%2FShanghai&forecast_days=8' \
  -o artifacts/shanghai-forecast.json
```

下载成功还不等于数据可用。下一步可以运行 `python -c` 查看顶层字段、时区、逐小时数组长度及首尾日期，再决定怎样计算。也可以用 `rg -n 'temperature_2m' artifacts/shanghai-forecast.json` 在刚下载到工作区的本地 JSON 文件中查找这个字段；这仍是本地文件搜索，不是网页搜索。

下面是一份可供对照的计算脚本。Agent 可以用 `exec` 执行 `cat > artifacts/average_temperature.py <<'PY'`，写入脚本内容，然后再用 `python artifacts/average_temperature.py` 运行它：

```python
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
import json

forecast = json.loads(Path("artifacts/shanghai-forecast.json").read_text(encoding="utf-8"))
if forecast.get("timezone") != "Asia/Shanghai":
    raise ValueError("预报时区不是 Asia/Shanghai")
if forecast.get("hourly_units", {}).get("temperature_2m") != "°C":
    raise ValueError("气温单位不是摄氏度")

times = forecast["hourly"]["time"]
temperatures = forecast["hourly"]["temperature_2m"]
if len(times) != len(temperatures):
    raise ValueError("时间与气温数组长度不同")

by_date = defaultdict(list)
for time, temperature in zip(times, temperatures):
    by_date[time[:10]].append(temperature)

today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
if not times or times[0][:10] != today:
    raise ValueError("预报起始日期不是上海当地的今天，请重新下载")
dates = sorted(date for date in by_date if date > today)[:7]
if len(dates) != 7 or any(
    len(by_date[date]) != 24 or any(value is None for value in by_date[date])
    for date in dates
):
    raise ValueError("未来七天的逐小时预报不完整")

for date in dates:
    print(f"{date}: {sum(by_date[date]) / 24:.1f} °C")
weekly_mean = sum(sum(by_date[date]) for date in dates) / 168
print(f"七天总体平均: {weekly_mean:.1f} °C")
```

脚本检查时区、单位、起始日期、数组长度和每天的 24 个值。若检查失败，命令返回非零退出码，Agent 应把失败原因告诉用户或修正问题。脚本用上海当地的今天核对预报起始日期；请求八天数据，是为了丢掉这个可能尚未结束的“今天”。这里展示的是一种可检查的实现，模型不必逐字生成相同代码，但算出的日期范围和口径必须一致。

`--trace-tools` 会在该轮回答后显示每次工具调用的轮次、调用 ID、参数和结果。它会显示命令及其输出，可能包含敏感内容，因此只在本地练习时开启。逐条看 trace：下载命令是否成功、JSON 字段是否被确认、脚本是否真的写入并运行、返回的数字是否来自脚本。最终回答中的来源应指向实际使用的预报接口；天气预报会变化，不能把一次运行得到的数字当作固定答案。

### 5. 做两个故障演练

先直接调用工具处理器，不必消耗模型请求。仍在 `code/` 目录运行：

```bash
docker compose exec agent python -c 'from agent.tools import execute_tool; print(execute_tool("exec", {"command": "python -c \"raise ValueError(123)\""}))'
```

观察 `exit_code` 和 `stderr`：脚本失败应如实返回，而不是生成一个成功答案。再把命令改成 `sleep 35`，观察 `timed_out: true`；这一步会等待约 30 秒。也可以传入空命令或缺少 `command` 的参数，观察程序返回 `error`。模型若收到这些结果，应判断是否需要改命令、重试或停止。

最后看 `agent.py` 中最多八轮的循环：它避免模型无限重复调用。轮数上限只能让程序停下，不能保证模型每次都选对命令。对天气结果的验收仍要检查来源、日期范围、24 小时完整性、计算过程和最终数字。

**本章验收：** 能解释 `exec` 的定义、调用和实际执行各在哪段代码里；能从工具步骤中还原下载、检查、写脚本、运行与回答的顺序；能说明命令的工作目录、网络和文件可见范围；能正确处理退出码、超时、截断以及缺失数据，不把失败当作成功。

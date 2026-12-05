# 教程 Agent 的 Harbor 评测

完整讲解与命令见 [第十五章](../../../tutorial/15-harbor-evaluation.md)。所有宿主机命令从 `code/` 运行。

- 宿主机：独立 Python 3.12 环境、Harbor 0.27.0、自定义适配器、Docker daemon 与 Compose 插件。
- 每个 trial：新建 Agent 容器，运行 `python -m agent.batch`，自动创建 UUID Session。
- verifier：独立镜像，使用固定版 WideSearch 评分实现；Agent 不接触 `gold.csv`。
- 网页：沿用第十二章的 `snapshot` 模式，从任务镜像中的固定摘记检索和读取，不需要 Brave API key；模型与裁判仍调用在线模型接口。
- 题目：`ws_zh_033`，原题及标准答案来自固定 revision，见 `tasks/ws_zh_033/provenance.json`。

## 最短运行流程

激活已安装 Harbor 的宿主机 Python 环境（可以是 `agent_tutorial` Conda 环境），进入仓库的 `code/` 目录，再加载模型与裁判配置：

```bash
export PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}"
bash evals/harbor/build-runtime.sh
python -m evals.harbor.configure
PYTHONPATH="$PWD${PYTHONPATH:+:$PYTHONPATH}" harbor agent schema evals.harbor.adapter:TutorialAgent
harbor run --config evals/harbor/configs/local.json --job-name ws033-single
python -m evals.harbor.summarize evals/harbor/jobs/ws033-single
```

`configure` 只写模型名和作答配置，不将密钥写进 `local.json`。若修改模板，再生成本地配置。运行时的网络范围、预算、Agent 版本与镜像 ID 都应随试验记录。

`No module named 'evals'` 表示宿主机导入路径缺少 `code/`。确认所在目录并设置上述 `PYTHONPATH` 后再运行。`configure --context-window 数值` 可显式设置本地估算预算；需要先核对模型容量。默认预算为 96000，长工具链可能超限，相关异常保存在 Agent 日志中。缺少 `answer.md` 或 reward 时，先检查 Agent 是否已提前失败。

`configs/sandbox.yaml` 是 Harbor 创建任务容器时使用的 overlay。它启用与第六章相同的 bwrap 运行前提，不挂载宿主机 Docker socket。日常使用的 `code/docker-compose.yml` 不承担 Harbor 调度。

`configs/widesearch.json` 和适配器默认使用 `web_mode="snapshot"`，材料路径为 `/workspace/inputs/web-snapshot.json`。`environment/sources.json` 按来源保存榜单、发行商与历年获奖记录的教学摘记，不包含最终关联答案；来源 URL 和获取日期随条目保存。材料为人工整理，不是原网页完整存档或官方基准语料。固定材料成绩不能直接与开放网络 WideSearch 成绩比较。已有 `local.json` 时重新生成配置，运行时使用新的 job 名；如需保留自定上下文预算，可加 `--context-window 数值`。

## 评分与故障

正式 verifier 需要 `WIDESEARCH_JUDGE_API_KEY`、`WIDESEARCH_JUDGE_BASE_URL` 和 `WIDESEARCH_JUDGE_MODEL`。`reward` 使用整行 F1，另外输出整表通过标记和行、单元格指标；不要把 F1 当作整题通过率。官方评分使用语义映射与模型裁判，模型名称和费用与 Agent 分开记录。

`tests/vendor/UPSTREAM.md` 说明官方源码的保留范围及连接层改动。`exact-diagnostic` 只用于离线诊断，不输出 reward。裁判调用或 JSON 校验失败时写入 `error.json` 并退出，不给出伪造的零分；重新评分前会清除旧 reward 和旧明细。

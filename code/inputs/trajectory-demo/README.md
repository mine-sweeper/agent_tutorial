# 从论文检索经历生成 Skill

完整运行步骤见 `tutorial/18-trajectory-learning.md`。本目录只提供练习问题，不预置生成结果或伪造轨迹。

1. 设置 `EXEC_NETWORK=true` 并更新容器，用 `chat --record-trajectory` 开始专用会话，不限定论文网站。使用已有 `exec` 调用 `curl` 访问公开接口，不开启 `--web-mode online`。
2. 输入 `first-task.md` 的问题，观察当前模型实际检索和读取的来源。
3. 输入 `correction.md` 的当次要求，继续执行，再退出。
4. 用 `learn --session UUID --name paper-search` 从真实轨迹生成候选 Skill。
5. 查看候选及来源，再将版本目录复制到公共 `skills/paper-search/`。
6. 保持同样的模型、命令联网与工具配置，开启新会话，输入 `new-task.md`。不指定网站和 Skill，观察是否读取了 Skill 并按该方法检索。

无需 Brave Key。Semantic Scholar 的相关性检索接口可能限流，可以根据实际情况尝试同站批量检索接口；大量返回先保存到会话 `tmp/`，再选取需要的部分。检查 HTTP 状态、JSON 内容和工具截断标记，不能把 `curl` 退出码 0 当成论文检索成功。必要时可启用已有 Browser Use 工具兜底，后续新会话保持相同工具配置。

候选生成调用当前配置的模型；不修改 Memory，不自动安装，也不覆盖已有候选版本。

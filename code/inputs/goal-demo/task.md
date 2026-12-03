# 金额展示项目依赖升级

将附件项目的 course-money 依赖从 1.0.0 升级到 2.0.0，适配 API 变化，保持原有金额展示行为。

在 artifacts/goal-demo/ 创建项目副本完成修改，inputs/ 中的原始材料保持不变。
将 project/ 的内容直接复制到 artifacts/goal-demo/，app.py、requirements.txt、build_wheels.py 位于该目录根部，不再套一层 project/。
requirements.txt 最终必须精确指定 course-money==2.0.0；在隔离虚拟环境实际安装并使用该版本。
原来的三项 unittest 测试必须全部通过，不得删除、跳过或修改测试；vendor/ 与 build_wheels.py 不得修改。
交付修改后的项目与 artifacts/goal-demo/report.md，报告说明改动、安装版本和实际测试结果。
不需要联网，不安装其他依赖，不修改外部项目。

请先检查材料，形成包含执行计划和验收标准的 Markdown 文件，等我确认后再执行。
确认后在上述范围内自行修复和验收，真正完成后再交付。

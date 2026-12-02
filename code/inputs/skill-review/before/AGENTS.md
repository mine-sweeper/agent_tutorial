# 报名统计项目约定

## 项目目标与任务范围
- 本项目将报名 CSV 转为记录，再按活动统计有效报名人数。
- 在本项目任务中，可以阅读实现、修复问题、补充测试并说明验证结果。
- 项目要求只适用于本目录及子目录，不用于其他项目和普通问答。

## 环境与业务定义
- 使用 Python 3.12 和标准库，不增加第三方运行依赖。
- 输入列为 registration_id、event、status；不原地修改输入文件。
- confirmed 表示有效报名，cancelled 表示取消报名，其他状态属于无效数据。

## 目录与接口
- src/importers/ 读取和校验 CSV，返回记录列表。
- src/statistics/ 计算人数，不负责文件读取。
- tests/ 使用标准库 unittest。
- 保持 read_registrations(path) 与 count_by_event(rows) 的名称、参数和返回类型兼容。
- 需要改变接口或业务口径时，说明影响；缺少必要定义时先确认。

## 运行与验证
- 命令从本项目根目录运行，不从外层 Agent 程序目录运行。
- 完整验证：python -m unittest discover -s tests -v
- 导入模块：python -m unittest discover -s tests -p test_importers.py -v
- 统计模块：python -m unittest discover -s tests -p test_statistics.py -v
- 先验证受影响模块，再运行完整验证；这个项目的检查不需要联网或安装依赖。

## 工程约定
- 修改前阅读相关实现、测试和适用的模块规则。
- 保留与任务无关的已有修改，不为修复一个问题重组整个项目。
- 缺陷修复要有能复现问题的测试，不删除断言或修改样例来掩盖错误。
- 在应用提供的可写副本中修改代码，原始输入目录保持只读。

## 交付与局部规则
- 最终说明修改文件、修复内容、测试命令和实际结果。
- 无法运行检查时报告原因及未验证范围，不声称已经通过。
- src/importers/AGENTS.md 补充导入模块规则。
- src/statistics/AGENTS.md 补充统计模块规则。

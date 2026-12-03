# 金额展示示例

这是用于离线教学的小项目，course-money 是本仓库提供的虚构依赖，不对应线上同名软件。
两个版本的源码都在 vendor/ 中，由 build_wheels.py 用标准库构建 wheel，无需联网或构建后端。

初始 app.py 使用 1.0.0 接口，返回行为是正确的。2.0.0 改变金额单位和参数形式：

- 1.0.0：format_money(cents: int)，金额单位为分，返回如“¥12.50”。
- 2.0.0：format_money(amount: Decimal, *, currency: str)，金额单位为元，需要 currency="CNY"。

升级不能仅修改版本号，还必须调整调用，保留零金额、小数与大金额的精度。
测试覆盖常规金额、零金额和大金额；不能通过浮点数转换金额。

在 artifacts/goal-demo/ 的项目副本下，可使用：

```bash
python build_wheels.py
python -m venv .venv
.venv/bin/python -m pip install --no-index --find-links dist -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -c 'from importlib.metadata import version; print(version("course-money"))'
```

dist/ 和 .venv/ 为生成目录；build_wheels.py 每次生成同样的两个本地 wheel。
验收时可重新运行 unittest，不需要联网、安装包或写项目文件。

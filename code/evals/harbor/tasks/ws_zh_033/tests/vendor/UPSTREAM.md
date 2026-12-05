# 固定版 WideSearch 评分源码

来源：https://github.com/ByteDance-Seed/WideSearch
提交：9825ba7b140b71d81b364793f86dabe4cfed6749
源码许可证：MIT，见 LICENSE。

- src/evaluation/evaluation.py、metric_utils.py 来自上游；保留评分公式、表格对齐与裁判 prompt。
- evaluation.py 移除了未使用的 pandarallel 导入和初始化，不影响单题评分。
- data_loader.py 只摘取 WideSearchQuery、WideSearchResponse 及原始表格解析；移除在线数据加载器。
- utils/utils.py 仅保留列名规范化函数。
- utils/llm.py 为本仓库适配层：使用 OpenAI-compatible API，并记录裁判调用、Token 和异常；校验裁判 JSON，禁止将裁判故障静默记为模型答错。
- exact-diagnostic 模式仅用于离线检查，不执行语义判分，不产生 Harbor reward。

原题和标准答案来自 Hugging Face ByteDance-Seed/WideSearch，固定 revision 及文件 SHA-256 见题包 provenance.json。源码的 MIT 声明不用于替代数据集自身的条款。

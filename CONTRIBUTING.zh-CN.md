# 参与 XPlayer 开发

[English](CONTRIBUTING.md) · [项目首页](README.zh-CN.md)

先阅读[智能体指南](AGENTS.zh-CN.md)和[开发指南](docs/zh-CN/development.md)。使用能说明任务范围的分支名，每次改动聚焦一个目标。C 代码沿用四个空格缩进，不用制表符或 `//` 注释，尽量将每行控制在 80 列以内。

用 `./script/tests/validate.sh build` 构建，用 `./script/tests/validate.sh test` 测试。如实记录结果，包括原有失败项。路径、命令或接口约定变化时同步更新文档。

提交标题用短语概括一项具体改动，例如 `Refactor script layout`，细节放入正文。用户明确要求提交当前工作时才提交。提交、发布和合并分别以用户的请求为准，之前的发布请求不适用于后续工作。

XQUIC 源码变更在其独立仓库中完成，遵循该仓库的 `CONTRIBUTING.md` 和 `AGENTS.md`。常规 XPlayer 改动遵循本项目规则。

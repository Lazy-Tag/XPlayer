# XPlayer 智能体指南

[English](AGENTS.md) · [项目首页](README.zh-CN.md)

本仓库由 XPlayer 维护。修改代码或构建配置前，先阅读[项目首页](README.zh-CN.md)、[贡献指南](CONTRIBUTING.zh-CN.md)和[开发指南](docs/zh-CN/development.md)。调整模块边界前阅读[架构说明](docs/zh-CN/architecture.md)。

## 维护范围

- `src/` 负责播放、ABR、预加载、带宽分配和下载。
- `script/` 负责实验、分析、训练和项目验证。
- 顶层 CMake、文档和 CI 由 XPlayer 维护。
- `third_party/xquic`、`third_party/mpshell` 和轨迹集是锁定版本的 Git 子模块。BoringSSL 是由 XQUIC 管理的嵌套子模块。

XPlayer 工作遵循本指南，无需读取或执行 XQUIC 的智能体指南、开发工具、议题检查、分支检查或 PR 流程。只有修改 XQUIC 依赖或其分支时才遵循该仓库的 `third_party/xquic/AGENTS.md`。在依赖仓库修改源码并发布分支，再更新父仓库的 gitlink。保持依赖可见性，不隐式更新锁定版本。

## 修改规则

- 除非任务要求，保留播放和实验的默认值。
- 基线分析使用 Dashlet、DeLoad 和 Gamora 的 XLINK 版本。除非用户另有要求，保持 Amphi 不变。
- 保留本地媒体、模型、实验结果和无关改动。
- 运行产物不写入子模块。
- C 代码沿用四个空格缩进，避免 `//` 注释。
- 修改行为或依赖路径时增加正常和错误路径测试。
- 架构、实验、训练和开发文档放入 `docs/`。长期重构前先在此记录需求和验收标准。OpenSpec 可用作本地笔记，`openspec/` 不纳入版本控制。

## 验证和发布

用 `./script/tests/validate.sh build` 和 `./script/tests/validate.sh test` 验证项目。通过 `./script/tests/validate.sh protocol` 单独收集 XQUIC 单元测试结果。报告实际结果，区分已有失败和新增回归。原始证据放在 Git 忽略的 `build/` 下，同步更新受影响的文档和 CI。机械性重构不处理无关的基线故障。

使用范围明确的工作分支。除非用户明确要求提交本次工作，完成编辑后保留未提交状态。提交、推送、创建 PR 或合并仅在收到对应请求后执行，之前的发布请求不授权后续自动提交。XPlayer 没有自动发布或运行 XQUIC PR 审查的要求。

每次提交的标题用短语说明一项具体改动，必要细节写在正文，避免在标题中写长句。

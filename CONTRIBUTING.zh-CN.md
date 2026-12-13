# 参与 XPlayer 开发

[English](CONTRIBUTING.md) · [项目首页](README.zh-CN.md)

1. 为本次改动创建分支。在[架构说明](docs/zh-CN/architecture.md)中查找播放、调度和传输模块的源码位置。
2. 为正常流程和相关的异常情况补充测试。命令、路径或输出格式有变动时，同步更新示例。
3. 运行 `./script/tests/validate.sh test`。在拉取请求中说明改动和[测试结果](docs/zh-CN/development.md#验证)。

C 代码使用四个空格缩进和块注释，每行尽量控制在 80 列以内。提交标题用短语说明具体改动，例如 `Fix ACK path selection`。

修改 XQUIC 源码时，请参阅其[贡献指南](third_party/xquic/CONTRIBUTING.md)。编程助手还应阅读 [AGENTS.md](AGENTS.md)。

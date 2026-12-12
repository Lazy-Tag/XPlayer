# XPlayer 开发指南

[English](../development.md) · [文档目录](README.md)

先阅读根目录的[智能体指南](../../AGENTS.zh-CN.md)和[架构说明](architecture.md)，了解各模块的维护边界。播放器、实验、顶层构建和文档的改动遵循 XPlayer 的规则，无需运行 XQUIC 的开发工具、议题检查、协议用例编号分配或 PR 预审流程。

为当前任务创建独立分支，保留无关改动。调整目录结构时，保持协议实现、模型和所选轨迹的文件内容不变，沿用原有播放选项与调度器设置。长期维护的架构、实验和开发文档放在 `docs/`。大型重构前先在此记录需求、设计与验收标准。OpenSpec 可用于本地规划，`openspec/` 已被忽略，不提交到仓库。

仅在用户明确要求提交本次工作时才创建提交。此前的提交、推送或历史改写请求不授权发布后续改动。提交标题用短语概括一项具体改动，细节放在正文。

## 验证

运行 `./script/tests/validate.sh build` 编译播放器和服务端。`./script/tests/validate.sh test` 还会确认这些程序可执行，并检查 CMake 在缺少 XQUIC 或 BoringSSL 时是否给出明确提示。使用 `./script/tests/validate.sh protocol` 单独运行 XQUIC 的 CUnit 测试。日志保存在 `<build>/artifacts/`。

- `XPLAYER_BUILD_DIR`、`XPLAYER_BUILD_JOBS`、`XPLAYER_BUILD_TYPE` 和 `XPLAYER_PYTHON` 分别指定构建目录、并发数、构建类型和 Python 解释器。
- 默认不构建 XQUIC 测试。如需构建，设置 `XPLAYER_XQUIC_TESTS=ON`。
- `XQC_SSL_TYPE` 和 `XQC_SSL_PATH` 用于选取已有的 TLS 后端。依赖下载入口见[项目首页](../../README.zh-CN.md#快速开始)。

行为变更需要覆盖正常和错误路径。调整依赖定位逻辑时，分别测试依赖齐全和未初始化的情况。将失败用例与基线对照，机械性重构不顺带修改无关运行逻辑。

## 依赖变更

修改 XQUIC 时遵循该仓库的 `third_party/xquic/AGENTS.md`。先发布依赖分支，再更新父仓库的 gitlink，确保递归检出能获取锁定的提交。更新数据集时同样需要显式更改锁定版本，并逐字节比较实验输入。常规安装不运行 `git submodule update --remote`。

子模块使用公开的 GitHub HTTPS 地址。已有仓库在根目录执行以下命令，同步地址、获取固定版本并检查子模块状态。

```bash
git submodule sync --recursive
git submodule update --init --recursive
git submodule status --recursive
```

## 实验环境

在支持网络命名空间、TUN 和启动脚本所需 sudo 权限的 Linux 上运行实验。使用 Debian 或 Ubuntu 时，从仓库根目录安装播放器与 Python 依赖。

```bash
sudo apt-get install build-essential cmake pkg-config libevent-dev \
    libxml2-dev libcunit1-dev openssl python3 python3-venv \
    iproute2 util-linux procps time
python3 -m venv .venv
source .venv/bin/activate
python -m pip install numpy torch tqdm pandas matplotlib scipy
```

递归检出后，BoringSSL 源码位于 `third_party/xquic/third_party/boringssl/`。安装 `third_party/mpshell/` 所需依赖，将修改版仿真器编译为 `build/mpshell/mpshell`。启动器需要可用的 `sudo -n`。

```bash
cmake -S third_party/xquic/third_party/boringssl -B build/boringssl \
    -DBUILD_SHARED_LIBS=0 -DCMAKE_C_FLAGS=-fPIC -DCMAKE_CXX_FLAGS=-fPIC
cmake --build build/boringssl --target ssl crypto --parallel 4
export XQC_SSL_LIBS="$PWD/build/boringssl/libssl.a;$PWD/build/boringssl/libcrypto.a"
./script/tests/validate.sh build
./script/tests/validate.sh test
```

后续使用这套 BoringSSL 验证时，保留 `XQC_SSL_LIBS`。构建过程会准备播放器、实验服务端和本地 TLS 文件。按照[视频资源说明](video-resources.md)在 `video_resources/bbb/default/video_set/` 单独准备媒体。默认视频使用 2 秒分片和固定的六档码率。

运行[首页实验](../../README.zh-CN.md#实验)时保持 Python 环境激活。从仓库根目录运行实验和绘图命令，默认结果目录为 `result/stats_<timestamp>/`。

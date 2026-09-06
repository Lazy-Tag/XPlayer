#!/usr/bin/env bash
# 文件名：get_interface_nload.sh
#
# 用法：./get_interface_nload.sh <wifi|lte>
# 说明：
#   * wifi : 监控第一个名字以 "cw-wifi" 开头的接口
#   * lte  : 监控第一个名字以 "cw-cell" 开头的接口（"lte" 或 "cell" 同义）
#
# 特性：
#   * 若监控过程中接口被删除或名称变化，脚本会在 1 秒内重新搜索并
#     自动切换到新的匹配接口，确保 nload 不间断监控。
#   * 若当前不存在符合规则的接口，则每秒重试一次直到出现为止。
#
# 依赖：
#   * nload
#   * ip (来自 iproute2)

set -euo pipefail

###############################################################################
# 参数检查
###############################################################################
if [[ $# -ne 1 ]]; then
    echo "Usage: $0 <wifi|lte>"
    exit 1
fi

mode="$1"
case "$mode" in
    wifi)  pattern='cw-wifi' ;;
    lte|cell) pattern='cw-cell' ;;
    *)
        echo "Invalid mode \"$mode\". Please use \"wifi\" or \"lte\"."
        exit 1
        ;;
esac

###############################################################################
# 辅助函数
###############################################################################
# 根据正则在 ip link 输出中找到第一个匹配接口
find_iface() {
    ip -o link show | awk -v pat="$pattern" -F': ' '$2 ~ "^"pat {print $2; exit}'
}

# 检测 nload 是否存在
if ! command -v nload >/dev/null 2>&1; then
    echo "Error: nload not found in PATH"
    exit 1
fi

###############################################################################
# 主循环：保持 nload 持续监控，接口变化时自动重连
###############################################################################
echo "Monitoring pattern: $pattern (mode=$mode)"
while true; do
    iface=$(find_iface || true)

    if [[ -z "$iface" ]]; then
        printf "[%(%F %T)T] No interface matching \"%s\". Waiting...\n" -1 "$pattern"
        sleep 1
        continue
    fi

    printf "[%(%F %T)T] Using interface: %s\n" -1 "$iface"

    # 启动 nload 后在后台守护其进程，并监测接口是否仍存在
    nload -t 100 "$iface" &
    nload_pid=$!

    # 守护循环：若接口消失或 nload 被手动退出，则跳出重试
    while kill -0 "$nload_pid" 2>/dev/null; do
        # 接口还在吗？
        if ! ip link show "$iface" &>/dev/null; then
            printf "\n[%(%F %T)T] Interface %s disappeared. Re-detecting...\n" -1 "$iface"
            kill "$nload_pid" 2>/dev/null || true
            wait "$nload_pid" 2>/dev/null || true
            break
        fi
        sleep 1
    done

    # 如果是手动 Ctrl-C 退出 nload，这里同步退出脚本
    if ! ip link show "$iface" &>/dev/null && ! kill -0 "$nload_pid" 2>/dev/null; then
        # 接口消失导致重试 —— 继续外层 while true
        continue
    else
        # 用户按下 Ctrl-C 退出 nload。再按一次 Ctrl-C 退出脚本
        trap "exit 0" INT
        printf "\n[%(%F %T)T] nload exited. Hit Ctrl-C again to quit script, or wait to reconnect...\n" -1
        sleep 1
    fi
done
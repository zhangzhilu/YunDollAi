#!/usr/bin/env bash
# YunDollAi 全链路一键拉起（开机自启 / 手动通用）
#
# 顺序：ASR+TTS(10096/10097) → LiveAct(10098，等预热 ready) → seed → API(8000) → vite(5173)
# 设计：
#   - 自后台化：脚本自身 setsid 脱离终端，SSH 断开/会话结束不影响拉起过程
#   - 幂等：端口已在监听的服务跳过，重复执行安全
#   - LiveAct 是硬依赖（API 启动会轮询它，超时 900s 失败），不 ready 则跳过 API
#   - speech 是软依赖：超时只告警不阻塞（API/LiveAct 不受影响，语音就绪后自然恢复）
# 日志：data/logs/start_all.log（tail -f 观察拉起过程）
# 停止：make -C /root/YunDollAi speech-down / liveact-down；API/vite 用 pkill -f '[u]vicorn' / '[v]ite'
set -u

REPO=/root/YunDollAi
LOGS="$REPO/data/logs"
YUNDOLL_PY=/usr/local/miniconda3/envs/yundoll/bin/python
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export HOME=/root

mkdir -p "$LOGS"

# ---- 自后台化：调用方（SSH/supervisor）退出不影响本脚本 --------------------
if [[ -z "${YUNDOLL_START_ALL_DETACHED:-}" ]]; then
  YUNDOLL_START_ALL_DETACHED=1 setsid nohup "$0" "$@" >>"$LOGS/start_all.log" 2>&1 < /dev/null &
  disown
  echo "start_all 已转入后台执行，跟踪日志：tail -f $LOGS/start_all.log"
  exit 0
fi

# ---- 防并发：supervisor 与手动同时触发只跑一份 ------------------------------
# 注意：fd9 会被子进程继承并长期持有锁，所以下面所有 spawn 命令都带 9>&- 关闭
LOCK_FILE=${YUNDOLL_START_ALL_LOCK:-$LOGS/.start_all.lock}
exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "[$(date '+%F %T')] 另一个 start_all 实例正在运行，本次退出"
  exit 0
fi

log() { echo "[$(date '+%F %T')] $*"; }

# 容器无 ss/netstat（iproute2 未装），用 bash 内建 /dev/tcp 探测端口
port_listening() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null && exec 3>&- 3<&-; }

# wait_http <名称> <URL> <超时秒> [期望grep串]；0=就绪 1=超时
wait_http() {
  local name=$1 url=$2 timeout=$3 expect=${4:-} t=0
  while (( t < timeout )); do
    local body
    if body=$(curl -fsS --max-time 5 "$url" 2>/dev/null); then
      if [[ -z "$expect" ]] || echo "$body" | grep -qE "$expect"; then
        log "$name 就绪（${t}s）"
        return 0
      fi
    fi
    sleep 5; t=$((t + 5))
    if (( t % 60 == 0 )); then log "$name 等待中…已 ${t}/${timeout}s"; fi
  done
  log "$name 等待超时（${timeout}s）"
  return 1
}

log "================ start_all 开始 ================"

# ---- 1. ASR + TTS（Makefile 内已 setsid） -----------------------------------
if port_listening 10096 && port_listening 10097; then
  log "ASR/TTS 已在运行，跳过 speech-up"
else
  log "启动 ASR+TTS（make speech-up）"
  make -C "$REPO" speech-up 9>&- >>"$LOGS/start_all.log" 2>&1 || log "speech-up 调用失败（继续，后面等端口）"
fi

# ---- 2. LiveAct 常驻出片服务（Makefile 内已 setsid） -------------------------
if port_listening 10098; then
  log "LiveAct 已在运行，跳过 liveact-up"
else
  log "启动 LiveAct（make liveact-up，模型装载+预热需 2.5-4 分钟）"
  make -C "$REPO" liveact-up 9>&- >>"$LOGS/start_all.log" 2>&1 || log "liveact-up 调用失败（继续，后面等健康）"
fi

# ---- 3. seed（秒级，与 LiveAct 预热并行） ------------------------------------
log "执行 make seed（幂等导入系统资产）"
if ! make -C "$REPO" seed 9>&- PYTHON="$YUNDOLL_PY" >>"$LOGS/start_all.log" 2>&1; then
  log "seed 失败，中止（API 数据库/资产不完整）"
  exit 1
fi

# ---- 4. 等 speech（软依赖，超时不阻塞） --------------------------------------
SPEECH_OK=1
wait_http "ASR(10096)" "http://127.0.0.1:10096/v1/models" 600 || SPEECH_OK=0
wait_http "TTS(10097)" "http://127.0.0.1:10097/v1/models" 600 || SPEECH_OK=0
(( SPEECH_OK )) || log "警告：speech 未就绪，语音功能暂不可用（就绪后自动恢复，无需重启 API）"

# ---- 5. 等 LiveAct ready（硬依赖，与 API 启动轮询同口径 900s） ---------------
LIVEACT_OK=1
if ! wait_http "LiveAct(10098)" "http://127.0.0.1:10098/health" 900 '"status" *: *"ready"'; then
  LIVEACT_OK=0
  log "错误：LiveAct 未 ready，跳过 API 启动（查 data/logs/liveact-server.log）"
fi

# ---- 6. API（uvicorn 8000，setsid 防 SSH 断开） ------------------------------
if (( LIVEACT_OK )); then
  if port_listening 8000; then
    log "API 已在运行，跳过"
  else
    log "启动 API（make dev → uvicorn :8000）"
    setsid nohup make -C "$REPO" dev 9>&- PYTHON="$YUNDOLL_PY" >"$LOGS/api.log" 2>&1 < /dev/null &
    disown
  fi
  wait_http "API(8000)" "http://127.0.0.1:8000/api/v1/health" 120 || log "错误：API 未就绪（查 data/logs/api.log）"
fi

# ---- 7. vite（5173，必须 --host，否则只绑 IPv6 localhost） -------------------
if port_listening 5173; then
  log "vite 已在运行，跳过"
else
  log "启动 vite（npm run dev --host :5173）"
  setsid nohup 9>&- npm --prefix "$REPO/apps/web" run dev -- --host >"$LOGS/vite.log" 2>&1 < /dev/null &
  disown
fi
t=0
while (( t < 60 )) && ! port_listening 5173; do sleep 3; t=$((t + 3)); done
port_listening 5173 && log "vite 就绪（${t}s）" || log "错误：vite 未就绪（查 data/logs/vite.log）"

# ---- 8. 汇总 -----------------------------------------------------------------
log "---- 端口状态 ----"
for p in 5173 8000 10096 10097 10098; do
  if port_listening "$p"; then log "  $p LISTEN"; else log "  $p 未监听"; fi
done
log "================ start_all 结束（speech_ok=$SPEECH_OK liveact_ok=$LIVEACT_OK） ================"

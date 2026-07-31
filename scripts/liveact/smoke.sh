#!/bin/bash
# LiveAct 冒烟/基准：记录 FPS / 显存 / 内存
# 用法: bash scripts/liveact/smoke.sh <single|dual> <run_tag> [extra generate.py args...]
# 示例（5.2 通过配置）:
#   单卡: bash scripts/liveact/smoke.sh single fp4-1gpu --fp4_gemm --fp8_kv_cache --t5_cpu --block_offload
#   双卡: bash scripts/liveact/smoke.sh dual   fp4-2gpu --fp4_gemm --t5_cpu --block_offload
#   （双卡勿加 --fp8_kv_cache：SP 路径与 FP8 KV 的 dtype 不兼容，见 third_party/LOCKS.md）
MODE=${1:?single|dual}
TAG=${2:?run_tag}
shift 2

cd /root/YunDollAi/third_party/SoulX-LiveAct || exit 1

# 冒烟输入自愈：6 秒截断音频 + 单条输入 json（缩短 torch.compile 预热外的等待）
[ -f examples/audio/smoke_6s.wav ] || ffmpeg -y -loglevel error -i examples/audio/1.wav -t 6 examples/audio/smoke_6s.wav
[ -f examples/smoke_single.json ] || cat > examples/smoke_single.json <<'EOF'
[
    {
        "prompt": "一个人在说话",
        "cond_image": "examples/image/1.png",
        "cond_audio": "examples/audio/smoke_6s.wav"
    }
]
EOF

source /usr/local/miniconda3/etc/profile.d/conda.sh
conda activate liveact
set -u  # conda 激活脚本引用未绑定变量，必须在 activate 之后再 set -u

CKPT=/root/YunDollAi/data/models/LiveAct
W2V=/root/YunDollAi/data/models/chinese-wav2vec2-base
mkdir -p /root/YunDollAi/data/benchmarks
GPU_LOG=/root/YunDollAi/data/benchmarks/smoke-${TAG}-gpu.csv
RUN_LOG=/root/YunDollAi/data/benchmarks/smoke-${TAG}.log

# 显存/功耗 1s 采样
nvidia-smi --query-gpu=index,memory.used,utilization.gpu,power.draw --format=csv,noheader -lms 1000 > "$GPU_LOG" 2>/dev/null &
SMI_PID=$!
MEM_BEFORE=$(free -g | awk '/^Mem:/{print $3}')

if [ "$MODE" = "dual" ]; then
  # sm_120 无 SAGE_FP8_SM90 kernel（Hopper 专用）→ 走 SAGE_AUTO 自动派发
  USE_CHANNELS_LAST_3D=1 CUDA_VISIBLE_DEVICES=0,1 LIVEACT_SP_ATTN=SAGE_AUTO \
  torchrun --nproc_per_node=2 --master_port=$((RANDOM % 5000 + 20000)) \
    generate.py \
    --size 416*720 --ckpt_dir "$CKPT" --wav2vec_dir "$W2V" \
    --fps 24 --dura_print --input_json examples/smoke_single.json "$@" 2>&1 | tee "$RUN_LOG"
else
  USE_CHANNELS_LAST_3D=1 CUDA_VISIBLE_DEVICES=0 \
  python generate.py \
    --size 416*720 --ckpt_dir "$CKPT" --wav2vec_dir "$W2V" \
    --fps 24 --dura_print --input_json examples/smoke_single.json "$@" 2>&1 | tee "$RUN_LOG"
fi
RC=${PIPESTATUS[0]}

kill $SMI_PID 2>/dev/null
MEM_AFTER=$(free -g | awk '/^Mem:/{print $3}')
echo "=== run_rc=$RC mem_before=${MEM_BEFORE}G mem_after=${MEM_AFTER}G gpu_log=$GPU_LOG run_log=$RUN_LOG"

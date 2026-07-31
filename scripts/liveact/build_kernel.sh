#!/bin/bash
# lightx2v_kernel 源码编译（FP4 GEMM，sm_120a 已在 CMakeLists 硬编码）
# CUTLASS_PATH 指向 third_party/cutlass 浅克隆
set -x
cd /root/YunDollAi/third_party/LightX2V/lightx2v_kernel || exit 1
export PATH=/usr/local/miniconda3/envs/liveact/bin:$PATH
export CUDA_HOME=/usr/local/miniconda3/envs/liveact
export MAX_JOBS=$(nproc)
export CMAKE_BUILD_PARALLEL_LEVEL=$(nproc)
/usr/local/miniconda3/envs/liveact/bin/python -m uv build --wheel \
    -Cbuild-dir=build . \
    -Ccmake.define.CUTLASS_PATH=/root/YunDollAi/third_party/cutlass \
    --color=always \
    --no-build-isolation
echo "exit=$?"

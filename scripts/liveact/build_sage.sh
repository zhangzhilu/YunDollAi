#!/bin/bash
# SageAttention v2.2.0 源码编译（sm_120 / RTX 5090）
# 用 env 内 CUDA 12.8 toolchain 匹配 torch 2.8.0+cu128，避免 nvcc 版本错位
# 注意：liveact env 激活会把 CC/CXX 钉成 conda gcc 14.3，其 sysroot 头文件
# （_Float32 等）nvcc 前端不认 → 必须改回系统 gcc 11.4（torch 以 $CC 作 -ccbin）
set -x
cd /root/YunDollAi/third_party/SageAttention || exit 1
export CUDA_HOME=/usr/local/miniconda3/envs/liveact
export PATH=/usr/local/miniconda3/envs/liveact/bin:$PATH
export CC=/usr/bin/gcc
export CXX=/usr/bin/g++
# conda CUDA 布局头文件在 targets/x86_64-linux/include，host g++ 编译
# （cuda_fp16.h 等）找不到 → 经 CPLUS_INCLUDE_PATH 显式注入（ninja 路径不吃 CXXFLAGS）
export CPLUS_INCLUDE_PATH=/usr/local/miniconda3/envs/liveact/targets/x86_64-linux/include${CPLUS_INCLUDE_PATH:+:$CPLUS_INCLUDE_PATH}
export TORCH_CUDA_ARCH_LIST="12.0"
export MAX_JOBS=$(nproc)
/usr/local/miniconda3/envs/liveact/bin/python setup.py install
echo "exit=$?"

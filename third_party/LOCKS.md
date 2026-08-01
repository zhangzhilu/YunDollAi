# third_party/LOCKS.md — 第三方仓库锁定记录

> 锁定日期：2026-07-30。所有安装命令必须以锁定 Commit 的官方文档为准，禁止跟随 main 自动升级。

## 锁定仓库

| 仓库 | URL | Commit SHA | 锁定日期 | 许可证 | 本地补丁 |
| --- | --- | --- | --- | --- | --- |
| speech-to-speech | https://github.com/huggingface/speech-to-speech | `c49a249921c80ae02cf43f395876b562483621d2` (2026-07-30) | 2026-07-30 | Apache-2.0（仓库内 LICENSE） | 无 |
| **SoulX-FlashHead**（2026-08-01 主路径） | https://github.com/Soul-AILab/SoulX-FlashHead | 待定（执行 5.0.a 时锁定；同 Soul-AILab 组织，沿用 B1 解除） | 2026-08-01 | 仓库根无 LICENSE；HF 模型卡 Apache-2.0 | 无（仅锁 Lite model） |
| ~~SoulX-LiveAct~~（2026-08-01 反转后归档） | https://github.com/Soul-AILab/SoulX-LiveAct | `ac8579b907756f228e975922a5159765c93c6a34` (2026-06-15) | 2026-07-30（已废） | ⚠️ 仓库根目录无 LICENSE；HF Apache-2.0 | ① `model_memory_sp.py`：SP 注意力后端改 `LIVEACT_SP_ATTN` 环境变量可选 |
| SageAttention（FlashHead 沿用） | https://github.com/thu-ml/SageAttention | `eb615cf6cf4d` = tag `v2.2.0` | 2026-07-31 | 待核验 | 无 |
| ~~LightX2V~~（LiveAct 专用，2026-08-01 归档） | https://github.com/ModelTC/LightX2V | `6fb7c1362b89`（main，2026-07-31 浅克隆） | 2026-07-31 | Apache-2.0 | 无 |
| ~~cutlass~~（LiveAct 专用依赖，2026-08-01 归档） | https://github.com/NVIDIA/cutlass | `f94ec46f4f63`（main） | 2026-07-31 | BSD-3-Clause | 无 |

### FP4 编译要点（2026-07-31 实测锁定）

- lightx2v_kernel 的 `CMakeLists.txt` 已硬编码 `-gencode=arch=compute_120a,code=sm_120a`（RTX 5090 目标），**不要**按网上笔记加 `CUTLASS_NVCC_ARCHS="90a"`（那是 H100/Hopper 的，加了反而编错）。
- 构建命令（官方 README）：`uv build --wheel -Cbuild-dir=build . -Ccmake.define.CUTLASS_PATH=<cutlass绝对路径> --no-build-isolation`，要求 torch ≥ 2.7 已装。
- LiveAct `generate.py` 的 `--fp4_gemm` 依赖 `lightx2v_kernel.gemm` 的 `scaled_nvfp4_quant` / `cutlass_scaled_nvfp4_mm`；`--fp8_gemm` 依赖 vllm==0.11.0。
- SageAttention 源码编译（脚本 `scripts/liveact/build_sage.sh`）：① liveact env 激活会把 `CC/CXX` 钉成 conda gcc 14.3，其 sysroot 头文件 nvcc 前端不认（`_Float32 undefined`）——必须 `CC=/usr/bin/gcc CXX=/usr/bin/g++`（torch 以 `$CC` 作 `-ccbin`）；② conda CUDA 头文件在 `targets/x86_64-linux/include`，host g++ 编译 `cuda_fp16.h` 找不到——经 `CPLUS_INCLUDE_PATH` 注入（ninja 路径不吃 CXXFLAGS）。系统需 `apt install build-essential`。
- `lightx2v_kernel` import 前必须先 `import torch`（其 .so 未带 libtorch RPATH；LiveAct 天然先 import torch，无碍）。

### 运行时依赖修正（2026-07-31 冒烟实测）

- **flash-attn 必须**（CLIP 走 `flash_attention(version=2)`）：装官方 wheel `flash_attn-2.8.3+cu12torch2.8cxx11abiTRUE-cp310`（GitHub release，v2.8.3 起才有 torch2.8 预编译），sm_120 前向实测通过。**xformers 已卸载**——其 import 钉 `flash-attn<=2.8.2` 与 2.8.3 冲突，而 LiveAct 内 xformers 调用全被注释、lightx2v 仅 ernie/ltx2 路径用到，Wan VAE 导入链不需要它。
- **双卡 SP 注意力**：`model_memory_sp.py` 硬编码 `AttnType.SAGE_FP8_SM90` 仅适用 Hopper；sm_120 断言失败。已打补丁改 `LIVEACT_SP_ATTN` 环境变量（默认不变），双卡跑法必须 `LIVEACT_SP_ATTN=SAGE_AUTO`。
- **`--fp8_kv_cache` 与双卡 SP 不兼容**（上游缺陷）：value 从 FP8 cache 取出与 rope 后的 q/k dtype 不一致，sageattn 断言 `same dtype` 失败。双卡只能用 bf16 KV cache（显存被序列并行对半分，25.3GB/卡 实测充裕）。单卡 fp8_kv 正常。
- **单卡必须 `--block_offload`**：FP4 无量化驻留压缩全部权重，单卡 32GB 不放 offload 直接 OOM（29.9GB 已分配还缺 640MiB）。

## 模型权重

| 模型 | 来源 | 许可证/协议 | 状态 |
| --- | --- | --- | --- |
| **SoulX-FlashHead-1_3B/Model_Lite**（2026-08-01 主路径） | https://huggingface.co/Soul-AILab/SoulX-FlashHead-1_3B/tree/main/Model_Lite | HF 模型卡 Apache-2.0 | ⬜ 待下载（5.0.a） |
| ~~SoulX-LiveAct (18B: 14B Wan2.1 + 4B audio)~~ | https://huggingface.co/Soul-AILab/LiveAct （魔搭镜像：https://modelscope.cn/models/Soul-AILab/LiveAct ） | HF 模型卡片标注 Apache-2.0 | ✅ 已下载（魔搭，`data/models/LiveAct/`，2026-08-01 归档；保留 30 天回退窗口） |
| **wav2vec2-base-960h**（FlashHead 默认） | https://huggingface.co/facebook/wav2vec2-base-960h | Apache-2.0 | ⬜ 待下载（5.0.a；替换旧 chinese-wav2vec2-base） |
| ~~chinese-wav2vec2-base~~ | https://huggingface.co/TencentGameMate/chinese-wav2vec2-base | 待核验 | ✅ 已下载；2026-08-01 起归档（保留 30 天） |
| Practical-RIFE v4.26（flownet.pkl） | https://huggingface.co/hzwer/RIFE （GitHub: hzwer/Practical-RIFE；LightX2V `tools/download_rife.py` 内置同一地址） | MIT | ✅ 已下载（`data/models/RIFE/v4.26/flownet.pkl`）；FlashHead Lite 不强依赖（feature flag 默认关闭） |
| Qwen3-TTS-12Hz-1.7B-CustomVoice | https://github.com/QwenLM/Qwen3-TTS（HuggingFace: Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice） | Apache-2.0 | ✅ 已在 10097 常驻（GPU1） |
| FunASR Paraformer-zh | https://github.com/modelscope/FunASR （HuggingFace 同名） | MIT | ⬜ 待下载（5.0 改造后引入，本地 CPU 推理） |
| Qwen3-ASR-1.7B（回退） | https://huggingface.co/Qwen/Qwen3-ASR-1.7B | Apache-2.0 | ⬜ 暂不下载（FunASR 即新默认，仅在 ASR_BACKEND=qwen 时下载） |

## 服务化封装（阶段 5.4，`services/liveact_worker/server.py` 对 generate.py@ac8579b 的移植偏离）

推理循环移植到常驻 HTTP 服务（third_party 不打补丁），偏离点：① 每 job 清零 KV cache（上游跨 input_json 条目复用脏 KV）；② 块边界广播检查点（取消/超时双 rank 同步退出）；③ 仅 rank0 写盘（上游双 rank 重复写同一 mp4）；④ 输出无声视频（音频由上层 mux）；⑤ 同参考图 CLIP/VAE 编码缓存；⑥ **出帧在 GPU 上归一化到 uint8**——torchrun 强制 `OMP_NUM_THREADS=1`，上游 `(videos+1)/2` CPU bf16 逐元素运算是单线程模拟（实测 6s 视频 ~30s），GPU 归一化 + imageio uint8 直写后后处理 <3s；⑦ 导出绕开 diffusers `export_to_video`（其内部 `frame*255` 假定 float 输入，uint8 会回绕），用 imageio.get_writer 直写；⑧ **出帧数按音频时长定长**（2026-08-01 阶段 5.5）——上游 `iter_total_num = int(audio_len/(4*8/fps))+1` 把首块也按 32 帧计（实际首块仅 21 帧）：音频 ≤2.67s 时少出 11 帧吞句尾语音，更长时又多出近 1 秒静音外推帧，mux 后音画时长差破 100ms 校验线丢段（实测段2 123ms）。改为 `1 + ceil((ceil(audio_len*fps) - 21)/32)` 生成到覆盖后裁到 `ceil(audio_len*fps)` 帧（误差 ≤1 帧），再进 RIFE。

## ⚠️ 许可证风险（阶段0 发现）

1. **SoulX-LiveAct 代码仓库未附带 LICENSE 文件**（截至锁定 Commit `ac8579b`）。在作者明确授权条款前，代码使用权属不明确；**模型权重 HF 卡片已核实标注 Apache-2.0**。
2. ~~实施约束（《数字人女友项目V1.0》停止规则）：许可证不明确时必须停止并报告。~~ **2026-07-31 用户拍板解除（B1）**：仓库私有、用途限定个人本地研发/学习/性能测试/个人 Demo，不构成阻塞；若未来转公开发布再复核（详见 docs/implementation-plan.md「已解除」）。
3. 行动项进展（2026-07-31）：GitHub issue [#13](https://github.com/Soul-AILab/SoulX-LiveAct/issues/13) 已于 2026-07-29 追问，**官方未回复，issue 仍 open，仓库根目录仍无 LICENSE**。

## 官方基准参数（**2026-08-01 切换 FlashHead Lite**）

### FlashHead Lite（主路径）

官方 `inference_script_single_gpu_lite.sh`：

```bash
CUDA_VISIBLE_DEVICES=0 \
python inference_script_single_gpu_lite.sh
# Single GPU — Model_Lite. Real-time on single RTX-4090 (up to 3 concurrent)
```

依赖（按官方 README）：torch==2.7.1 + cu128、transformers（>=4.x）、diffusers、FFmpeg（apt 或 conda-forge）、flash_attn==2.8.0.post2、SageAttention==2.2.0（可选）。conda env `flashhead`，Python 3.10。

**官方实测**（README Highlights）：Model_Lite 单卡 RTX-4090 ≈ 96 FPS（单路）或 ≥25 FPS（3 路并发）。RTX 5090 优于 4090（同代际性能差距约 1.3×），本机预期 ≈60-80 FPS 单路、≥30 FPS 3 路并发。FP4 量化需装自定义 kernel（后续阶段 5.2 实测）。

### ~~LiveAct 路径（归档，2026-08-01 反转后仅供对照基准）~~

~~单卡 RTX 5090（FP8 KV Cache + CPU Model Offloading）约 6 FPS；双 H100/H200 约 20 FPS（720×416 或 512×512）。2026-05-27 加入 RTX 5090 FP4 GEMM 支持，无官方端到端 FPS。~~

#!/usr/bin/env python3
"""阶段 0 环境检查：GPU / CPU / 内存 / 磁盘 / 系统依赖。

退出码：0 = 全部通过；1 = 存在阻塞项（blocking）；2 = 存在警告。
结果以 JSON 打印并写入 docs/stages/stage-0-env.json。
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path

# 《数字人女友项目V1.0》§4.1 推荐配置
MIN_RAM_GB = 128
MIN_DISK_GB = 900  # 1TB 系统盘最低要求（近似）
RECOMMENDED = {"gpu": "NVIDIA GeForce RTX 5090", "ram_gb": 128}


@dataclass
class Check:
    name: str
    status: str  # pass | warn | blocking
    detail: str


@dataclass
class Report:
    checks: list[Check] = field(default_factory=list)

    def add(self, name: str, status: str, detail: str) -> None:
        self.checks.append(Check(name, status, detail))
        mark = {"pass": "PASS", "warn": "WARN", "blocking": "BLOCK"}[status]
        print(f"[{mark:5s}] {name}: {detail}")

    @property
    def exit_code(self) -> int:
        if any(c.status == "blocking" for c in self.checks):
            return 1
        if any(c.status == "warn" for c in self.checks):
            return 2
        return 0


def _run(cmd: list[str]) -> tuple[int, str]:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        return proc.returncode, (proc.stdout + proc.stderr).strip()
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


def check_gpu(report: Report) -> None:
    code, out = _run(["nvidia-smi", "--query-gpu=name,memory.total,driver_version", "--format=csv,noheader"])
    if code != 0:
        report.add("gpu", "blocking", f"nvidia-smi 不可用: {out}")
        return
    name, mem, driver = [p.strip() for p in out.splitlines()[0].split(",")]
    if "RTX 5090" not in name:
        report.add("gpu", "blocking", f"GPU 不是 RTX 5090: {name}（方案要求 RTX 5090 32GB）")
        return
    mem_gb = int(mem.replace("MiB", "").strip()) / 1024
    status = "pass" if mem_gb >= 30 else "blocking"
    report.add("gpu", status, f"{name}, 显存 {mem_gb:.0f}GB, 驱动 {driver}")


def check_ram(report: Report) -> None:
    mem_kb = int(Path("/proc/meminfo").read_text().split("MemTotal:")[1].split("kB")[0].strip())
    ram_gb = mem_kb / 1024 / 1024
    if ram_gb >= MIN_RAM_GB:
        report.add("ram", "pass", f"{ram_gb:.0f}GB ≥ {MIN_RAM_GB}GB")
    else:
        report.add(
            "ram",
            "blocking",
            f"{ram_gb:.0f}GB < 最低 {MIN_RAM_GB}GB：LiveAct 消费级路径依赖 CPU 模型卸载，"
            "内存不足将导致官方 FP8 基准无法运行（阶段5阻塞）",
        )


def check_disk(report: Report) -> None:
    usage = shutil.disk_usage("/")
    free_gb = usage.free / 1024**3
    if free_gb >= MIN_DISK_GB:
        report.add("disk", "pass", f"根分区可用 {free_gb:.0f}GB")
    else:
        report.add(
            "disk",
            "warn",
            f"根分区可用 {free_gb:.0f}GB < 建议 {MIN_DISK_GB}GB：18B 模型权重 + 媒体缓存可能放不下，"
            "建议挂载独立模型盘并设置 LIVEACT_MODEL_PATH",
        )


def check_cpu(report: Report) -> None:
    cores = 0
    for line in Path("/proc/cpuinfo").read_text().splitlines():
        if line.startswith("processor"):
            cores += 1
    status = "pass" if cores >= 16 else "warn"
    report.add("cpu", status, f"{cores} 核（Block Offload 对 CPU/内存带宽敏感，建议 ≥16 核）")


def check_binary(report: Report, name: str, required: bool = True) -> None:
    path = shutil.which(name)
    if path:
        report.add(f"bin:{name}", "pass", path)
    else:
        report.add(f"bin:{name}", "blocking" if required else "warn", f"未找到 {name}")


def check_os(report: Report) -> None:
    text = Path("/etc/os-release").read_text()
    ok = "22.04" in text and "Ubuntu" in text
    report.add(
        "os",
        "pass" if ok else "warn",
        next((line for line in text.splitlines() if line.startswith("PRETTY_NAME")), "?"),
    )


def main() -> int:
    report = Report()
    check_os(report)
    check_gpu(report)
    check_cpu(report)
    check_ram(report)
    check_disk(report)
    for binary in ["ffmpeg", "ffprobe", "sox", "redis-server", "git", "node", "npm"]:
        check_binary(report, binary, required=binary not in {"node", "npm"})
    check_binary(report, "docker", required=False)

    out = Path("docs/stages/stage-0-env.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    print(f"\n环境检查报告已写入 {out}，退出码 {report.exit_code}")
    return report.exit_code


if __name__ == "__main__":
    sys.exit(main())

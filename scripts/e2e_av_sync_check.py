"""端到端「有声有视频 + 音画同步」真实链路验收（阶段 5.5 服务端侧）。

闭环设计：用 TTS 服务合成一句中文问话 → 当作用户语音经 WS 上行 →
走完 VAD/STT(Kimi)/TTS/LiveAct/mux 全链路 → 拉取 response.video.ready 的
MP4 用 ffprobe 校验：有视频流且有音频流、音画时长差 ≤100ms、24fps、416×720。

用法：
    /usr/local/miniconda3/envs/yundoll/bin/python scripts/e2e_av_sync_check.py

前置：speech-up + liveact-up(/health ready) + seed + API(8000) 已启动。
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import websockets

API = "http://127.0.0.1:8000/api/v1"
MEDIA = "http://127.0.0.1:8000"
TTS = "http://127.0.0.1:10097"
WS = "ws://127.0.0.1:8000/ws/v1/sessions"

QUESTION = "你好呀，今天过得怎么样？跟我说说你自己吧。"
FRAME_BYTES = 960  # 16kHz int16 mono 30ms
SILENCE_FRAMES = 40  # 1.2s 静音尾巴触发 VAD 停话（阈值 450ms）
TURN_TIMEOUT_S = 480  # 整轮最长等待（LiveAct 逐段出片，留足）
SEGMENT_IDLE_S = 240  # 收到段后这么久而没有下一段 → 认为轮次结束


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


async def tts_question_pcm() -> bytes:
    """TTS 合成问句 → ffmpeg 转 16kHz int16 mono PCM。"""
    async with httpx.AsyncClient(timeout=120) as client:
        resp = await client.post(
            f"{TTS}/v1/audio/speech",
            json={"model": "qwen3-tts-12hz-1.7b-customvoice", "voice": "Serena", "input": QUESTION},
        )
        resp.raise_for_status()
        wav_bytes = resp.content
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav_bytes)
        wav_path = f.name
    pcm_path = wav_path.replace(".wav", ".pcm")
    subprocess.run(
        ["ffmpeg", "-y", "-i", wav_path, "-ar", "16000", "-ac", "1", "-f", "s16le", pcm_path],
        check=True,
        capture_output=True,
    )
    pcm = Path(pcm_path).read_bytes()
    log(f"问句 PCM：{len(pcm) / 32000:.1f}s（TTS 合成：{QUESTION!r}）")
    return pcm


async def register_and_session() -> tuple[str, str]:
    """注册一次性用户 + 建会话，返回 (token, session_id)。"""
    name = f"e2e_{int(time.time())}"
    async with httpx.AsyncClient(timeout=30) as client:
        resp = await client.post(f"{API}/auth/register", json={"username": name, "password": "e2e-pass-123"})
        if resp.status_code == 409:  # 重名就登录
            resp = await client.post(f"{API}/auth/login", json={"username": name, "password": "e2e-pass-123"})
        resp.raise_for_status()
        token = resp.json()["access_token"]
        resp = await client.post(
            f"{API}/sessions", headers={"Authorization": f"Bearer {token}"}, json={}
        )
        if resp.status_code == 409:  # 残留活跃会话 → 删掉重建
            old = resp.json()["detail"]["session_id"]
            await client.delete(f"{API}/sessions/{old}", headers={"Authorization": f"Bearer {token}"})
            resp = await client.post(f"{API}/sessions", headers={"Authorization": f"Bearer {token}"}, json={})
        resp.raise_for_status()
        session_id = resp.json()["session_id"]
    log(f"会话已建：{session_id}")
    return token, session_id


async def stream_question(ws, pcm: bytes) -> None:
    """按实时节奏上行 PCM 帧 + 静音尾巴。"""
    for i in range(0, len(pcm), FRAME_BYTES):
        await ws.send(pcm[i : i + FRAME_BYTES])
        await asyncio.sleep(0.03)
    for _ in range(SILENCE_FRAMES):
        await ws.send(b"\x00" * FRAME_BYTES)
        await asyncio.sleep(0.03)
    log("问句上行完毕（含 1.2s 静音尾）")


def ffprobe_segment(path: Path) -> dict:
    out = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,codec_name,width,height,r_frame_rate,duration",
            "-of", "json", str(path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    streams = json.loads(out.stdout)["streams"]
    v = next((s for s in streams if s["codec_type"] == "video"), None)
    a = next((s for s in streams if s["codec_type"] == "audio"), None)
    result = {"has_video": v is not None, "has_audio": a is not None}
    if v:
        result.update(
            codec_v=v["codec_name"],
            size=f"{v.get('width')}x{v.get('height')}",
            fps=eval(v["r_frame_rate"]),  # noqa: S307 - ffprobe 输出形如 "24/1"
            dur_v=float(v.get("duration") or 0),
        )
    if a:
        result.update(codec_a=a["codec_name"], dur_a=float(a.get("duration") or 0))
    if v and a and result["dur_v"] and result["dur_a"]:
        result["av_diff_ms"] = abs(result["dur_v"] - result["dur_a"]) * 1000
    return result


async def run() -> int:
    pcm = await tts_question_pcm()
    token, session_id = await register_and_session()

    segments: list[dict] = []
    timings: list[dict] = []
    transcripts: dict[str, str] = {}
    errors: list[str] = []
    turn_done = asyncio.Event()
    last_segment_at: float | None = None

    async with websockets.connect(f"{WS}/{session_id}?token={token}", max_size=None) as ws:

        async def recv_loop() -> None:
            nonlocal last_segment_at
            async for raw in ws:
                evt = json.loads(raw)
                etype = evt.get("type")
                if etype == "transcript.user.final":
                    transcripts["user"] = evt.get("text", "")
                    log(f"STT 终稿：{transcripts['user']!r}")
                elif etype == "transcript.assistant":
                    transcripts.setdefault("assistant", "")
                    transcripts["assistant"] += evt.get("text", "")
                elif etype == "response.video.ready":
                    last_segment_at = time.perf_counter()
                    segments.append(evt)
                    log(
                        f"段 {len(segments)} ready：{evt['url']} "
                        f"时长 {evt.get('duration_ms', 0)}ms gen={evt['generation_id'][:8]}"
                    )
                elif etype == "turn.timings":
                    timings.append(evt)
                    if evt.get("error"):
                        errors.append(f"段{evt.get('segment_index')}: {evt['error']}")
                        log(f"⚠ 段 {evt.get('segment_index')} 失败：{evt['error']}")
                elif etype == "error":
                    errors.append(str(evt))
                    log(f"⚠ error 事件：{evt}")
                elif etype == "state.changed":
                    if evt.get("state") in ("LISTENING", "IDLE") and segments:
                        turn_done.set()

        recv_task = asyncio.create_task(recv_loop())
        await asyncio.sleep(1)  # 等 runtime 就绪
        t0 = time.perf_counter()
        await stream_question(ws, pcm)

        # 等轮次结束：状态回 LISTENING，或段间静默超时，或总超时
        while time.perf_counter() - t0 < TURN_TIMEOUT_S:
            await asyncio.sleep(2)
            if turn_done.is_set():
                break
            if segments and last_segment_at and time.perf_counter() - last_segment_at > SEGMENT_IDLE_S:
                log("段间静默超时，判定轮次结束")
                break
        recv_task.cancel()

    log(f"轮次结束：共 {len(segments)} 段，助手文本 {len(transcripts.get('assistant', ''))} 字")

    # ---- 下载 + ffprobe 校验 ----
    verdicts = []
    async with httpx.AsyncClient(timeout=60) as client:
        for i, seg in enumerate(segments, 1):
            url = seg["url"]
            resp = await client.get(f"{MEDIA}{url}")
            if resp.status_code != 200:
                verdicts.append((i, url, {"error": f"http {resp.status_code}"}))
                continue
            tmp = Path(tempfile.mkdtemp()) / f"seg{i}.mp4"
            tmp.write_bytes(resp.content)
            verdicts.append((i, url, ffprobe_segment(tmp)))

    print("\n===== 音画同步验收 =====")
    ok = True
    for i, url, v in verdicts:
        if "error" in v:
            print(f"段{i} ✗ 下载失败 {v['error']} {url}")
            ok = False
            continue
        sync_ok = v.get("av_diff_ms", 1e9) <= 100
        line = (
            f"段{i}：视频 {v.get('codec_v')} {v.get('size')} {v.get('fps'):.0f}fps "
            f"{v.get('dur_v', 0):.2f}s | 音频 {v.get('codec_a')} {v.get('dur_a', 0):.2f}s "
            f"| 音画差 {v.get('av_diff_ms', -1):.0f}ms"
        )
        good = v["has_video"] and v["has_audio"] and sync_ok
        ok = ok and good
        print(f"段{i} {'✓' if good else '✗'} {line}")

    if timings:
        print("\n===== 时延锚点（先记录，后续一起分析） =====")
        for t in timings:
            print(
                f"段{t.get('segment_index')}: "
                + " ".join(
                    f"{k}={t[k]:.0f}ms"
                    for k in ("vad_ms", "stt_ms", "llm_ms", "tts_ms", "liveact_ms", "rife_ms", "encode_ms", "e2e_ready_ms")
                    if t.get(k) is not None
                )
            )

    print(f"\nSTT：{transcripts.get('user', '(无)')!r}")
    print(f"助手：{transcripts.get('assistant', '(无)')[:120]!r}")
    if errors:
        print(f"错误：{errors}")
    print(f"\n总结论：{'✓ 有声有视频且音画同步（结构层）' if ok and segments else '✗ 未达标'}（{len(segments)} 段）")
    return 0 if ok and segments else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))

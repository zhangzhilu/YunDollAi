// 分段时延瀑布数据源：服务端 turn.timings 事件（VAD→Encode，服务端钟）+
// 前端 canplay 补测（Network = /media 拉取，PerformanceResourceTiming；
// Browser = 拉取完成→canplay 解码缓冲）。
// 仅 DEBUG 面板消费；生产构建无面板时仅保留最近 30 段记录，开销可忽略。

import { useSyncExternalStore } from "react";
import type { TurnTimingsEvent } from "../api/types";

export interface SegmentLatency {
  turnId: string;
  generationId: string;
  segmentIndex: number;
  // 服务端分段（ms，null = 未采集）
  vadMs: number | null;
  sttMs: number | null;
  llmMs: number | null;
  ttsMs: number | null;
  // 2026-08-01 拓扑反转：主读 `flashheadMs`（FlashHead Lite 推理耗时）；
  // `liveactMs` 保留读旧 WS 事件 `liveact_ms` 字段，30 天回退窗口。
  flashheadMs: number | null;
  liveactMs: number | null; // @deprecated 旧 LiveAct 双卡路径
  rifeMs: number | null; // @deprecated MVP 不启用 RIFE
  encodeMs: number | null;
  e2eReadyMs: number | null; // 停话→本段 ready 发出（服务端钟）
  error: string | null; // 非空 = 本段失败原因（失败轮次也发 turn.timings）
  // 前端补测
  recvAt: number | null; // performance.now()：收到 response.video.ready
  networkMs: number | null; // /media 媒体拉取跨度（含 range 请求）
  browserMs: number | null; // 拉取完成→canplay（解码/缓冲）
  clientTailMs: number | null; // 收到 ready→canplay 全长（network+browser 的和校验）
}

const MAX_SEGMENTS = 30;

let segments: SegmentLatency[] = [];
const listeners = new Set<() => void>();

function emit(): void {
  listeners.forEach((fn) => fn());
}

function upsert(generationId: string): SegmentLatency {
  let seg = segments.find((s) => s.generationId === generationId);
  if (!seg) {
    seg = {
      turnId: "",
      generationId,
      segmentIndex: 0,
      vadMs: null,
      sttMs: null,
      llmMs: null,
      ttsMs: null,
      flashheadMs: null,
      liveactMs: null,
      rifeMs: null,
      encodeMs: null,
      e2eReadyMs: null,
      error: null,
      recvAt: null,
      networkMs: null,
      browserMs: null,
      clientTailMs: null,
    };
    segments = [...segments.slice(-(MAX_SEGMENTS - 1)), seg];
  }
  return seg;
}

/** response.video.ready 到达：记录接收时刻（前端钟）与媒体 URL（供资源计时关联）。 */
const readyUrls = new Map<string, string>();

export function noteVideoReady(generationId: string, url: string): void {
  const seg = upsert(generationId);
  seg.recvAt = performance.now();
  readyUrls.set(generationId, url);
  emit();
}

/** turn.timings 到达：合并服务端分段耗时。 */
export function noteTimings(t: TurnTimingsEvent): void {
  const seg = upsert(t.generation_id);
  seg.turnId = t.turn_id;
  seg.segmentIndex = t.segment_index;
  seg.vadMs = t.vad_ms;
  seg.sttMs = t.stt_ms;
  seg.llmMs = t.llm_ms;
  seg.ttsMs = t.tts_ms;
  // 2026-08-01 拓扑反转：主字段 `flashhead_ms`；若服务端只发了旧 `liveact_ms`（旧 LiveAct 路径）则兜底读
  seg.flashheadMs = t.flashhead_ms ?? t.liveact_ms;
  seg.liveactMs = t.liveact_ms;
  seg.rifeMs = t.rife_ms;
  seg.encodeMs = t.encode_ms;
  seg.e2eReadyMs = t.e2e_ready_ms;
  seg.error = t.error ?? null;
  emit();
}

/** 回答视频 canplay：补测 Network（媒体拉取）与 Browser（解码缓冲）。 */
export function noteCanplay(generationId: string): void {
  const seg = segments.find((s) => s.generationId === generationId);
  if (!seg || seg.recvAt == null) return;
  const now = performance.now();
  seg.clientTailMs = now - seg.recvAt;

  const url = readyUrls.get(generationId);
  let networkMs: number | null = null;
  if (url) {
    // <video> 可能发多个 range 请求：取同名资源首 fetchStart→末 responseEnd 的跨度
    const absolute = new URL(url, location.href).href;
    const entries = performance
      .getEntriesByName(absolute)
      .filter((e): e is PerformanceResourceTiming => "responseEnd" in e);
    if (entries.length > 0) {
      const start = Math.min(...entries.map((e) => e.fetchStart));
      const end = Math.max(...entries.map((e) => e.responseEnd));
      networkMs = Math.max(0, end - start);
    }
  }
  seg.networkMs = networkMs;
  seg.browserMs =
    networkMs == null ? seg.clientTailMs : Math.max(0, seg.clientTailMs - networkMs);
  emit();
}

interface Stage {
  key: string;
  ms: number | null;
  note?: string;
}

/** 生成 ASCII 瀑布图（等宽字体渲染）：各段条块起点 = 其时间偏移，共享 0→total 轴。 */
export function buildWaterfall(seg: SegmentLatency): string {
  const stages: Stage[] = [
    { key: "VAD", ms: seg.vadMs },
    { key: "STT", ms: seg.sttMs },
    { key: "LLM", ms: seg.llmMs },
    { key: "TTS", ms: seg.ttsMs },
    {
      key: "FlashHead", // 2026-08-01 拓扑反转：主引擎 SoulX-FlashHead Lite（单卡 GPU0）
      ms: seg.flashheadMs ?? seg.liveactMs, // 兜底读旧字段，30 天回退窗口
      // RIFE 已 deprecated（V1.0 spec §9.5：补帧不解决生成落后）；保留 note 仅当确有数据
      note: seg.rifeMs != null && seg.rifeMs > 0 ? `含RIFE ${Math.round(seg.rifeMs)}ms（已 deprecated）` : undefined,
    },
    { key: "Encode", ms: seg.encodeMs },
    { key: "Network", ms: seg.networkMs },
    { key: "Browser", ms: seg.browserMs },
  ];
  // VAD 在停话判定锚点之前：轴 0 = 声学停话，服务端各段在其后依次堆叠
  const serverTotal = (seg.vadMs ?? 0) + (seg.e2eReadyMs ?? 0);
  const tail = seg.clientTailMs ?? 0;
  const total = serverTotal + tail;

  const lines: string[] = [];
  if (seg.error) lines.push(`✗ 本段失败：${seg.error}`);
  if (total <= 0) {
    lines.push("（等待本段数据…）");
    return lines.join("\n");
  }

  const W = 30; // 条区宽度（字符）
  const bar = (start: number, ms: number): string => {
    // 各段之和与 E2E 实测可能有缝隙（调度/发送开销）：钳制防溢出轴宽
    const off = Math.min(W, Math.round((start / total) * W));
    const len = Math.max(1, Math.min(W + 1 - off, Math.round((ms / total) * W)));
    return " ".repeat(off) + "█".repeat(len);
  };
  const fmt = (ms: number) => `${Math.round(ms)}ms`;

  lines.push(`0ms${" ".repeat(Math.max(1, W))}${fmt(total)}`);
  let cursor = 0; // 当前段起点（ms）
  stages.forEach((stage, i) => {
    const branch = i === stages.length - 1 ? "└─" : "├─";
    const label = stage.key.padEnd(8);
    if (stage.ms == null) {
      // 失败段的空字段 = 流程未到达（非"测量中"），不许误导
      lines.push(`${branch} ${label}${seg.error ? "（未到达）" : "（测量中…）"}`);
      return;
    }
    const note = stage.note ? ` ${stage.note}` : "";
    lines.push(`${branch} ${label} ${bar(cursor, stage.ms)} ${fmt(stage.ms)}${note}`);
    cursor += stage.ms;
  });
  return lines.join("\n");
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useLatencies(): SegmentLatency[] {
  return useSyncExternalStore(subscribe, () => segments);
}

/** 复制诊断信息用：最近一轮全部分段的瀑布文本。 */
export function buildLatencyReport(): string {
  if (segments.length === 0) return "（无时延数据）";
  const latestTurn = segments[segments.length - 1].turnId;
  const segs = segments.filter((s) => s.turnId === latestTurn);
  return segs
    .map((s) => `段${s.segmentIndex} ${s.generationId}\n${buildWaterfall(s)}`)
    .join("\n\n");
}

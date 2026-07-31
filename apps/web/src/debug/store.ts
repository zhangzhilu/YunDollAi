// 调试面板数据源：环形事件日志 + 当前状态键值。
// 入口按钮仅在开发构建（import.meta.env.DEV）渲染，生产构建无调试 UI，
// 但日志照常记录（零 UI 开销），复制诊断信息时仍可用。

import { useSyncExternalStore } from "react";
import { buildLatencyReport } from "./latency";

export type DebugLevel = "info" | "warn" | "error";

export interface DebugEvent {
  id: number;
  ts: number; // Date.now()
  level: DebugLevel;
  source: string; // api / ws / session / media / state / mic
  message: string;
  data?: unknown;
}

const MAX_EVENTS = 300;

let events: DebugEvent[] = [];
let status: Record<string, string> = {};
let seq = 0;
const listeners = new Set<() => void>();

function emit(): void {
  listeners.forEach((fn) => fn());
}

export function debugLog(level: DebugLevel, source: string, message: string, data?: unknown): void {
  events = [...events.slice(-(MAX_EVENTS - 1)), { id: ++seq, ts: Date.now(), level, source, message, data }];
  emit();
}

export const debugInfo = (source: string, message: string, data?: unknown): void =>
  debugLog("info", source, message, data);
export const debugWarn = (source: string, message: string, data?: unknown): void =>
  debugLog("warn", source, message, data);
export const debugError = (source: string, message: string, data?: unknown): void =>
  debugLog("error", source, message, data);

/** 更新面板"状态"区的一个键；value 为 null/undefined 时移除该键。 */
export function setDebugStatus(key: string, value: string | null | undefined): void {
  if (value == null || value === "") {
    if (!(key in status)) return;
    const next = { ...status };
    delete next[key];
    status = next;
  } else {
    status = { ...status, [key]: value };
  }
  emit();
}

export function clearDebugEvents(): void {
  events = [];
  emit();
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function useDebugEvents(): DebugEvent[] {
  return useSyncExternalStore(subscribe, () => events);
}

export function useDebugStatus(): Record<string, string> {
  return useSyncExternalStore(subscribe, () => status);
}

function formatTs(ts: number): string {
  const d = new Date(ts);
  const p = (n: number, w = 2) => String(n).padStart(w, "0");
  return `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}.${p(d.getMilliseconds(), 3)}`;
}

function safeStringify(data: unknown): string {
  if (data == null) return "";
  try {
    const s = JSON.stringify(data);
    return s.length > 500 ? `${s.slice(0, 500)}…` : s;
  } catch {
    return String(data);
  }
}

/** 生成可复制给开发者的纯文本诊断报告。 */
export function buildDebugReport(): string {
  const lines: string[] = [
    "# YunDollAi 调试报告",
    `时间: ${new Date().toISOString()}`,
    `页面: ${location.href}`,
    `UA: ${navigator.userAgent}`,
    "",
    "## 状态",
    ...Object.entries(status).map(([k, v]) => `${k}: ${v}`),
    "",
    "## 时延瀑布（最近一轮）",
    buildLatencyReport(),
    "",
    "## 事件日志（新→旧）",
    ...[...events].reverse().map(
      (e) =>
        `${formatTs(e.ts)} [${e.level}] [${e.source}] ${e.message}${e.data != null ? ` ${safeStringify(e.data)}` : ""}`,
    ),
  ];
  return lines.join("\n");
}

export { formatTs, safeStringify };

// 调试侧栏（仅开发构建可见）：右侧固定面板，两列布局——
// 左列：状态（上）+ 时延瀑布（下，最新一轮在最上）；右列：事件日志。
// 用途：排障时一眼看到 状态机/session/WS/媒体/系统资源 全貌，日志可复制带走。

import { useEffect, useRef, useState } from "react";
import { buildWaterfall, useLatencies } from "../debug/latency";
import {
  buildDebugReport,
  clearDebugEvents,
  formatTs,
  safeStringify,
  setDebugStatus,
  useDebugEvents,
  useDebugStatus,
} from "../debug/store";

interface SystemSnapshot {
  cpu_count: number;
  mem: { total_gb?: number; used_gb?: number; pct?: number };
  disk: { total_gb?: number; used_gb?: number; pct?: number };
  gpus: Array<{ index: number; name: string; mem_total_mib: number; mem_used_mib: number; mem_pct: number }>;
}

const SYSTEM_KEYS = ["CPU", "内存", "磁盘"]; // GPU 键动态生成（GPU0/GPU1…）

/** 面板打开期间每 3s 轮询 /health/system，写入状态区；关闭时清键防陈旧。 */
function useSystemMetrics(): void {
  useEffect(() => {
    let stopped = false;
    async function poll() {
      try {
        const resp = await fetch("/api/v1/health/system");
        if (!resp.ok) return;
        const data = (await resp.json()) as SystemSnapshot;
        if (stopped) return;
        setDebugStatus("CPU", `${data.cpu_count} 核`);
        if (data.mem.total_gb != null) {
          setDebugStatus("内存", `${data.mem.used_gb}/${data.mem.total_gb} GB（${data.mem.pct}%）`);
        }
        setDebugStatus("磁盘", `${data.disk.used_gb}/${data.disk.total_gb} GB（${data.disk.pct}%）`);
        data.gpus.forEach((g) => {
          const used = (g.mem_used_mib / 1024).toFixed(1);
          const total = (g.mem_total_mib / 1024).toFixed(1);
          setDebugStatus(`GPU${g.index}`, `${g.name} · ${used}/${total} GB（${g.mem_pct}%）`);
        });
      } catch {
        // 面板轮询失败不打搅用户：保持上一次值
      }
    }
    void poll();
    const timer = window.setInterval(poll, 3000);
    return () => {
      stopped = true;
      window.clearInterval(timer);
      SYSTEM_KEYS.forEach((k) => setDebugStatus(k, null));
      for (let i = 0; i < 8; i += 1) setDebugStatus(`GPU${i}`, null);
    };
  }, []);
}

export function DebugPanel({ onClose }: { onClose: () => void }) {
  const events = useDebugEvents();
  const status = useDebugStatus();
  const latencies = useLatencies();
  const [copied, setCopied] = useState(false);
  const logEndRef = useRef<HTMLDivElement>(null);

  useSystemMetrics();

  useEffect(() => {
    logEndRef.current?.scrollIntoView({ block: "end" });
  }, [events]);

  async function copyReport() {
    try {
      await navigator.clipboard.writeText(buildDebugReport());
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      // 剪贴板不可用（非安全上下文）时降级：选中文本让用户手动复制
      setCopied(false);
    }
  }

  // 时延瀑布：最新的一段在最上面，旧的依次向下
  const segmentsNewestFirst = [...latencies].reverse();

  return (
    <div className="debug-panel">
      <div className="debug-header">
        <span className="debug-title">DEBUG</span>
        <button className="debug-btn" onClick={copyReport}>
          {copied ? "已复制 ✓" : "复制诊断信息"}
        </button>
        <button className="debug-btn" onClick={clearDebugEvents}>
          清空
        </button>
        <button className="debug-btn debug-close" onClick={onClose} aria-label="关闭调试面板">
          ✕
        </button>
      </div>

      <div className="debug-body">
        <div className="debug-col-main">
          <div className="debug-section">
            <h3>状态</h3>
            <table className="debug-kv">
              <tbody>
                {Object.keys(status).length === 0 && (
                  <tr>
                    <td className="debug-dim">（暂无状态）</td>
                  </tr>
                )}
                {Object.entries(status).map(([k, v]) => (
                  <tr key={k}>
                    <td className="debug-key">{k}</td>
                    <td className="debug-val">{v}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="debug-section">
            <h3>时延瀑布</h3>
            {segmentsNewestFirst.length === 0 && (
              <div className="debug-dim">（完成一轮对话后此处展示各段耗时分解）</div>
            )}
            {segmentsNewestFirst.map((seg) => (
              <div key={seg.generationId} className="debug-waterfall">
                <div className="debug-waterfall-title">
                  段{seg.segmentIndex} · {seg.generationId}
                </div>
                <pre>{buildWaterfall(seg)}</pre>
              </div>
            ))}
          </div>
        </div>

        <div className="debug-section debug-log-section">
          <h3>日志（{events.length}）</h3>
          <div className="debug-log">
            {events.length === 0 && <div className="debug-dim">（暂无日志，操作页面后此处会滚动刷新）</div>}
            {events.map((e) => (
              <div key={e.id} className={`debug-line debug-${e.level}`}>
                <span className="debug-ts">{formatTs(e.ts)}</span>
                <span className="debug-src">[{e.source}]</span>
                <span className="debug-msg">
                  {e.message}
                  {e.data != null && <span className="debug-data"> {safeStringify(e.data)}</span>}
                </span>
              </div>
            ))}
            <div ref={logEndRef} />
          </div>
        </div>
      </div>
    </div>
  );
}

// 调试侧栏（仅开发构建可见）：右侧固定面板，展示实时状态键值 + 事件日志。
// 用途：排障时一眼看到 状态机/session/WS/媒体 全貌，日志可复制带走。

import { useEffect, useRef, useState } from "react";
import { buildWaterfall, useLatencies } from "../debug/latency";
import {
  buildDebugReport,
  clearDebugEvents,
  formatTs,
  safeStringify,
  useDebugEvents,
  useDebugStatus,
} from "../debug/store";

export function DebugPanel({ onClose }: { onClose: () => void }) {
  const events = useDebugEvents();
  const status = useDebugStatus();
  const latencies = useLatencies();
  const [copied, setCopied] = useState(false);
  const logEndRef = useRef<HTMLDivElement>(null);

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

  // 时延瀑布：只渲染最近一轮（turn）的全部分段
  const latestTurn = latencies.length > 0 ? latencies[latencies.length - 1].turnId : "";
  const turnSegments = latencies.filter((s) => s.turnId === latestTurn);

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

      <div className="debug-section">
        <h3>时延瀑布（最近一轮）</h3>
        {turnSegments.length === 0 && <div className="debug-dim">（完成一轮对话后此处展示各段耗时分解）</div>}
        {turnSegments.map((seg) => (
          <div key={seg.generationId} className="debug-waterfall">
            <div className="debug-waterfall-title">
              段{seg.segmentIndex} · {seg.generationId}
            </div>
            <pre>{buildWaterfall(seg)}</pre>
          </div>
        ))}
      </div>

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
  );
}

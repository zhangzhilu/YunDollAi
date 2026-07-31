// 对话页（沉浸式版，按 界面.png 设计）：
// 整个背景 = 人物视频；左侧窄栏纯文字（配置入口 + 对话历史）；
// 底部中央 Siri 风格圆形对话钮；全部无按钮框/文本框，仅文字与光圈。
// 业务逻辑不变：麦克风 PCM 上行 + WSS 事件 + 状态机 + 双播放器（§2.7、§10.3）。

import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiFetch, ApiRequestError } from "../api/client";
import { createSessionOnce } from "../api/session";
import type { AppearanceDetail, ServerEvent, SessionOut, SessionState } from "../api/types";
import { MicCapture } from "../audio/capture";
import { DebugPanel } from "../components/DebugPanel";
import { DualPlayer } from "../components/DualPlayer";
import { noteCanplay, noteTimings, noteVideoReady } from "../debug/latency";
import { debugError, debugInfo, setDebugStatus } from "../debug/store";
import { FrontendStateMachine } from "../state/machine";
import { SessionSocket } from "../ws/client";

const STATE_TEXT: Record<SessionState, string> = {
  OFFLINE: "离线",
  WARMING_UP: "正在唤醒…",
  IDLE: "点一下圆环，开始说话",
  LISTENING: "正在聆听…",
  ACKNOWLEDGING: "嗯，我在",
  PREPARING: "正在想…",
  READY: "",
  SPEAKING: "",
  INTERRUPTED: "",
  ERROR: "出了点问题，再试一次",
};

interface DialogTurn {
  role: "user" | "assistant";
  text: string;
}

interface QueuedResponse {
  url: string;
  generationId: string;
}

export function ChatPage() {
  const navigate = useNavigate();
  const [state, setState] = useState<SessionState>("OFFLINE");
  const [stateMedia, setStateMedia] = useState<Record<string, string>>({});
  // 回答分段播放队列：服务端逐段产片、ready 即到即发，若直接覆盖 responseUrl
  // 会截断正在播放的上一段；排队后只有"播完"才推进队首，保证每段播完整。
  // queueRef 同步镜像：WS 回调/onResponseEnded 读最新队列，不依赖渲染闭包。
  const [responseQueue, setResponseQueue] = useState<QueuedResponse[]>([]);
  const queueRef = useRef<QueuedResponse[]>([]);
  const responseUrl = responseQueue[0]?.url ?? null;
  const [history, setHistory] = useState<DialogTurn[]>([]);
  const [userPartial, setUserPartial] = useState("");
  const [micActive, setMicActive] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [debugOpen, setDebugOpen] = useState(false);

  const machineRef = useRef(new FrontendStateMachine());
  const socketRef = useRef<SessionSocket | null>(null);
  const micRef = useRef(new MicCapture());
  const sessionRef = useRef<SessionOut | null>(null);
  const assistantOpenRef = useRef(false); // 当前是否有一条未说完的 assistant 轮次
  const historyEndRef = useRef<HTMLDivElement>(null);

  // 历史自动滚到底部
  useEffect(() => {
    historyEndRef.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [history, userPartial]);

  // 通知同步到调试面板状态区
  useEffect(() => {
    setDebugStatus("通知", notice);
  }, [notice]);

  // 会话生命周期：创建 → 拉状态素材 → 建 WSS（逻辑与之前一致）
  useEffect(() => {
    const machine = machineRef.current;
    machine.onChange((next) => {
      setState(next);
      setDebugStatus("状态机", next);
    });
    machine.transition("WARMING_UP");

    let cancelled = false;
    (async () => {
      try {
        debugInfo("session", "创建会话…");
        const session = await createSessionOnce();
        if (cancelled) return;
        sessionRef.current = session;
        const snapshot = session.snapshot as { appearance_asset_id: string; voice_asset_id?: string };
        debugInfo("session", "会话已创建", { session_id: session.session_id, snapshot });
        setDebugStatus("session_id", session.session_id);
        setDebugStatus("形象", snapshot.appearance_asset_id);
        if (snapshot.voice_asset_id) setDebugStatus("声音", snapshot.voice_asset_id);

        const appearance = await apiFetch<AppearanceDetail>(
          `/api/v1/catalog/appearances/${snapshot.appearance_asset_id}`,
        );
        if (cancelled) return;
        setStateMedia(appearance.state_media);
        debugInfo("session", "状态素材已加载", appearance.state_media);

        const socket = new SessionSocket(session.session_id, handleServerEvent, () => {
          setNotice("连接中断，正在重连…");
        });
        socketRef.current = socket;
        socket.connect();
      } catch (err) {
        console.error(err);
        if (err instanceof ApiRequestError) {
          debugError("session", "会话创建失败", {
            status: err.status,
            code: err.code,
            message: err.message,
            detail: err.detail,
          });
        } else {
          debugError("session", "会话创建失败（非 API 错误）", err instanceof Error ? err.message : String(err));
        }
        machineRef.current.transition("ERROR");
        setNotice("会话创建失败，请重新进入");
      }
    })();

    return () => {
      cancelled = true;
      socketRef.current?.close();
      void micRef.current.stop();
      const session = sessionRef.current;
      if (session) {
        void apiFetch(`/api/v1/sessions/${session.session_id}`, { method: "DELETE" }).catch(() => undefined);
      }
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleServerEvent = useCallback((event: ServerEvent) => {
    const machine = machineRef.current;
    switch (event.type) {
      case "state.changed":
        machine.applyServerState(event.state);
        if (event.state === "IDLE") assistantOpenRef.current = false;
        break;
      case "transcript.user.partial":
        setUserPartial(event.text);
        break;
      case "transcript.user.final":
        setUserPartial("");
        assistantOpenRef.current = false; // 新一轮：下一条 assistant 另起一段
        setHistory((h) => [...h, { role: "user", text: event.text }]);
        break;
      case "transcript.assistant":
        setHistory((h) => {
          if (assistantOpenRef.current && h.length > 0 && h[h.length - 1].role === "assistant") {
            // 同一轮的分段追加（流式）
            const next = [...h];
            next[next.length - 1] = { role: "assistant", text: next[next.length - 1].text + event.text };
            return next;
          }
          assistantOpenRef.current = true;
          return [...h, { role: "assistant", text: event.text }];
        });
        break;
      case "response.video.ready": {
        noteVideoReady(event.generation_id, event.url); // 时延瀑布前端钟起点
        queueRef.current = [...queueRef.current, { url: event.url, generationId: event.generation_id }];
        setResponseQueue(queueRef.current);
        setDebugStatus("分段队列", String(queueRef.current.length));
        break;
      }
      case "turn.timings":
        noteTimings(event); // 服务端分段耗时 → DEBUG 瀑布图
        break;
      case "response.cancelled":
        queueRef.current = [];
        setResponseQueue([]);
        setDebugStatus("分段队列", "0"); // 打断/换轮：未播分段一并作废
        break;
      case "asset.fallback":
        setNotice("当前声音暂时不可用，已切换到备用声音");
        window.setTimeout(() => setNotice(null), 5000);
        break;
      case "error":
        debugError("server", event.message, { code: event.code });
        setNotice(event.message);
        break;
      default:
        break;
    }
  }, []);

  const toggleMic = useCallback(async () => {
    if (micRef.current.active) {
      await micRef.current.stop();
      setMicActive(false);
      setDebugStatus("麦克风", "关");
      return;
    }
    try {
      await micRef.current.start((chunk) => socketRef.current?.sendPcm(chunk));
      setMicActive(true);
      setDebugStatus("麦克风", "开");
    } catch (err) {
      console.error(err);
      debugError("mic", "麦克风启动失败", err instanceof Error ? err.message : String(err));
      setNotice("麦克风权限被拒绝或不可用（需要 localhost 或 HTTPS）");
      window.setTimeout(() => setNotice(null), 4000);
    }
  }, []);

  const interrupt = useCallback(() => {
    socketRef.current?.sendCancel();
    machineRef.current.applyServerState("LISTENING");
  }, []);

  const speakingLike = state === "SPEAKING" || state === "PREPARING" || state === "READY";
  const orbClass = [
    "siri-orb",
    micActive && state === "LISTENING" ? "orb-listening" : "",
    speakingLike ? "orb-speaking" : "",
  ]
    .filter(Boolean)
    .join(" ");

  return (
    <div className="chat-page immersive">
      <DualPlayer
        stateMedia={stateMedia}
        state={state}
        responseUrl={responseUrl}
        onReady={() => {
          machineRef.current.applyServerState("READY");
          const head = queueRef.current[0];
          if (head) {
            socketRef.current?.sendReady(head.generationId); // client_canplay_ms 上报
            noteCanplay(head.generationId); // 时延瀑布 Network/Browser 补测
          }
        }}
        onResponseEnded={() => {
          // 播完一段：推进队首；队列排空 = 本轮全部说完（服务端 IDLE 在全部
          // 出片后就已送达，这里以"播完"为准收束状态）
          const next = queueRef.current.slice(1);
          queueRef.current = next;
          setResponseQueue(next);
          setDebugStatus("分段队列", String(next.length));
          if (next.length === 0) machineRef.current.applyServerState("IDLE");
        }}
      />

      {/* 左侧窄栏：配置入口 + 对话历史（纯文字，无框） */}
      <aside className="side-rail">
        <div className="rail-actions">
          <button className="text-action rail-config" onClick={() => navigate("/settings")}>
            CONFIG
          </button>
          {import.meta.env.DEV && (
            <button
              className={`text-action rail-debug ${debugOpen ? "active" : ""}`}
              onClick={() => setDebugOpen((v) => !v)}
            >
              DEBUG
            </button>
          )}
        </div>
        <div className="rail-history">
          {history.map((turn, i) => (
            <p key={i} className={turn.role === "assistant" ? "line-assistant" : "line-user"}>
              {turn.text}
            </p>
          ))}
          {userPartial && <p className="line-user line-partial">{userPartial}</p>}
          <div ref={historyEndRef} />
        </div>
      </aside>

      {notice && <div className="floating-notice">{notice}</div>}

      {import.meta.env.DEV && debugOpen && <DebugPanel onClose={() => setDebugOpen(false)} />}

      {/* 底部中央：Siri 风格圆环 + 纯文字状态/打断 */}
      <div className="orb-dock">
        {speakingLike && (
          <button className="text-action interrupt-text" onClick={interrupt}>
            打断
          </button>
        )}
        <button
          className={orbClass}
          onClick={() => void toggleMic()}
          aria-label={micActive ? "停止说话" : "开始说话"}
        >
          <span className="orb-core" />
        </button>
        <span className="orb-caption">{STATE_TEXT[state]}</span>
      </div>
    </div>
  );
}

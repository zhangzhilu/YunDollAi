// 对话页：麦克风 + WSS + 状态机 + 双播放器 + 字幕 + 打断（§2.7、§10）

import { useCallback, useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiFetch } from "../api/client";
import type { AppearanceDetail, ServerEvent, SessionOut, SessionState } from "../api/types";
import { MicCapture } from "../audio/capture";
import { DualPlayer } from "../components/DualPlayer";
import { Subtitles } from "../components/Subtitles";
import { FrontendStateMachine } from "../state/machine";
import { SessionSocket } from "../ws/client";

const STATE_LABELS: Record<SessionState, string> = {
  OFFLINE: "离线",
  WARMING_UP: "预热中…",
  IDLE: "待机",
  LISTENING: "正在聆听",
  ACKNOWLEDGING: "收到",
  PREPARING: "正在准备回答…",
  READY: "即将回答",
  SPEAKING: "正在回答",
  INTERRUPTED: "已打断",
  ERROR: "出了点问题",
};

export function ChatPage() {
  const navigate = useNavigate();
  const [state, setState] = useState<SessionState>("OFFLINE");
  const [stateMedia, setStateMedia] = useState<Record<string, string>>({});
  const [responseUrl, setResponseUrl] = useState<string | null>(null);
  const [userPartial, setUserPartial] = useState("");
  const [userFinal, setUserFinal] = useState("");
  const [assistant, setAssistant] = useState("");
  const [micActive, setMicActive] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const machineRef = useRef(new FrontendStateMachine());
  const socketRef = useRef<SessionSocket | null>(null);
  const micRef = useRef(new MicCapture());
  const sessionRef = useRef<SessionOut | null>(null);

  // 状态机 → React 状态
  useEffect(() => {
    const machine = machineRef.current;
    machine.onChange((next) => setState(next));
    machine.transition("WARMING_UP");

    let cancelled = false;
    (async () => {
      try {
        // 1) 创建会话（服务端锁定资产快照）
        const session = await apiFetch<SessionOut>("/api/v1/sessions", { method: "POST" });
        if (cancelled) return;
        sessionRef.current = session;

        // 2) 拉取会话人物的状態素材（Player A）
        const snapshot = session.snapshot as { appearance_asset_id: string };
        const appearance = await apiFetch<AppearanceDetail>(
          `/api/v1/catalog/appearances/${snapshot.appearance_asset_id}`,
        );
        if (cancelled) return;
        setStateMedia(appearance.state_media);

        // 3) 建立 WSS
        const socket = new SessionSocket(session.session_id, handleServerEvent, () => {
          setNotice("连接中断，正在重连…");
        });
        socketRef.current = socket;
        socket.connect();
      } catch (err) {
        console.error(err);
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
        if (event.state === "IDLE") {
          setAssistant("");
          setUserFinal("");
        }
        break;
      case "transcript.user.partial":
        setUserPartial(event.text);
        break;
      case "transcript.user.final":
        setUserFinal(event.text);
        setUserPartial("");
        break;
      case "transcript.assistant":
        setAssistant(event.text);
        break;
      case "response.video.ready":
        setResponseUrl(event.url); // 交给 Player B 预加载，canplay 后才切换（§9.1）
        break;
      case "response.cancelled":
        setResponseUrl(null);
        break;
      case "asset.fallback":
        setNotice("当前声音暂时不可用，已切换到备用声音");
        window.setTimeout(() => setNotice(null), 5000);
        break;
      case "error":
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
      return;
    }
    try {
      await micRef.current.start((chunk) => socketRef.current?.sendPcm(chunk));
      setMicActive(true);
    } catch (err) {
      console.error(err);
      setNotice("麦克风权限被拒绝或不可用（需要 HTTPS 与授权）");
    }
  }, []);

  const interrupt = useCallback(() => {
    socketRef.current?.sendCancel(); // 前端立即停止由状态事件驱动
    machineRef.current.applyServerState("LISTENING");
  }, []);

  return (
    <div className="chat-page">
      <DualPlayer
        stateMedia={stateMedia}
        state={state}
        responseUrl={responseUrl}
        onReady={() => machineRef.current.applyServerState("READY")}
        onResponseEnded={() => {
          setResponseUrl(null);
          machineRef.current.applyServerState("IDLE");
        }}
      />
      <Subtitles userPartial={userPartial} userFinal={userFinal} assistant={assistant} />

      <header className="chat-header">
        <button className="link" onClick={() => navigate("/library")}>
          角色库
        </button>
        <span className={`state-badge state-${state.toLowerCase()}`}>{STATE_LABELS[state]}</span>
        <button className="link" onClick={() => navigate("/settings")}>
          设置
        </button>
      </header>

      {notice && <div className="notice">{notice}</div>}

      <footer className="chat-controls">
        <button className={`mic-button ${micActive ? "active" : ""}`} onClick={() => void toggleMic()}>
          {micActive ? "🎙️ 停止说话" : "🎤 开始说话"}
        </button>
        {(state === "SPEAKING" || state === "PREPARING" || state === "READY") && (
          <button className="interrupt-button" onClick={interrupt}>
            打断
          </button>
        )}
      </footer>
    </div>
  );
}

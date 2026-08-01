// API 类型：与 packages/contracts 一一对应（改名必须双侧同步）

export type AssetSourceType = "SYSTEM_DEFAULT" | "SYSTEM_PRESET" | "USER_CUSTOM" | "USER_CLONE" | "USER_DESIGN";
export type AssetStatus =
  | "DRAFT" | "VALIDATING" | "NORMALIZING" | "PROVISIONING" | "PROCESSING"
  | "PREVIEW_READY" | "READY" | "FAILED" | "UNPUBLISHED" | "DELETE_PENDING" | "DELETED";
export type SessionState =
  | "OFFLINE" | "WARMING_UP" | "IDLE" | "LISTENING" | "ACKNOWLEDGING"
  | "PREPARING" | "READY" | "SPEAKING" | "INTERRUPTED" | "ERROR";

export interface TokenPair {
  access_token: string;
  refresh_token: string;
  token_type: string;
  expires_in: number;
}

export interface AppearanceSummary {
  appearance_asset_id: string;
  name: string;
  source_type: AssetSourceType;
  status: AssetStatus;
  version: number;
  is_default: boolean;
  thumbnail_url: string | null;
  preview_url: string | null;
}

export interface AppearanceDetail extends AppearanceSummary {
  state_media: Record<string, string>;
  error_code: string | null;
  progress: number | null;
}

export interface VoiceSummary {
  voice_asset_id: string;
  name: string;
  source_type: AssetSourceType;
  status: AssetStatus;
  version: number;
  is_default: boolean;
  provider: string | null;
  language: string;
  tags: string[];
  preview_url: string | null;
}

export interface CharacterProfile {
  profile_id: string;
  user_id: string;
  appearance_asset_id: string;
  appearance_version: number;
  voice_asset_id: string;
  voice_version: number;
  persona_version: number;
  pending_profile: {
    appearance_asset_id: string;
    appearance_version: number;
    voice_asset_id: string;
    voice_version: number;
  } | null;
}

export interface SessionOut {
  session_id: string;
  state: SessionState;
  active_generation_id: string | null;
  snapshot: Record<string, unknown>;
}

export interface ApiError {
  error: { code: string; message: string; detail: Record<string, unknown> };
}

// ---- WS 事件（与 packages/contracts/events.py 对应）----

export interface TurnTimingsEvent {
  type: "turn.timings";
  turn_id: string;
  generation_id: string;
  segment_index: number;
  vad_ms: number | null;
  stt_ms: number | null;
  llm_ms: number | null;
  tts_ms: number | null;
  // 2026-08-01 加细分：找"视频断续+延迟大"的瓶颈
  tts_first_byte_ms?: number | null;
  tts_queue_ms?: number | null;
  // 2026-08-01 拓扑反转：服务端 `flashhead_ms` 为主，`liveact_ms` 字段保留读旧版兼容
  flashhead_ms?: number | null;
  flashhead_queue_ms?: number | null;
  flashhead_run_ms?: number | null;
  liveact_ms: number | null; // @deprecated 旧 LiveAct 双卡路径用
  rife_ms: number | null; // @deprecated MVP 不启用 RIFE
  encode_ms: number | null;
  mux_ms?: number | null;
  validate_ms?: number | null;
  e2e_ready_ms: number | null;
  error?: string | null; // 非空 = 本段失败原因（失败轮次也发送，瀑布图须可见）
}

export type ServerEvent =
  | { type: "state.changed"; state: SessionState; turn_id?: string }
  | { type: "session.profile.snapshot"; appearance_asset_id: string; voice_asset_id: string }
  | { type: "transcript.user.partial"; text: string }
  | { type: "transcript.user.final"; text: string }
  | { type: "transcript.assistant"; text: string; emotion: string }
  | { type: "response.video.ready"; generation_id: string; turn_id: string; url: string; duration_ms: number; emotion: string }
  | { type: "asset.processing.progress"; asset_type: string; asset_id: string; state: string; progress: number }
  | { type: "response.cancelled"; generation_id: string }
  | TurnTimingsEvent
  | { type: "asset.fallback"; asset_type: string; from_asset_id: string; to_asset_id: string; reason: string }
  | { type: "error"; code: string; message: string };

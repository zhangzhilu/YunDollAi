// 角色库：形象/声音目录浏览 + 原子选择（§2.4、§2.8）
// 门禁要点：选择走 PUT /profiles/selection 服务端原子事务；
// 活跃会话期间的选择写 pending_profile，下一会话生效（§3.3 会话快照不可变）。

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiFetch, ApiRequestError } from "../api/client";
import type { AppearanceSummary, CharacterProfile, VoiceSummary } from "../api/types";

const SOURCE_BADGES: Record<string, string> = {
  SYSTEM_DEFAULT: "默认",
  SYSTEM_PRESET: "预置",
  USER_CUSTOM: "自定义",
  USER_CLONE: "克隆",
  USER_DESIGN: "设计",
};

export function LibraryPage() {
  const navigate = useNavigate();
  const [appearances, setAppearances] = useState<AppearanceSummary[]>([]);
  const [voices, setVoices] = useState<VoiceSummary[]>([]);
  const [profile, setProfile] = useState<CharacterProfile | null>(null);
  const [pickedAppearance, setPickedAppearance] = useState<string | null>(null);
  const [pickedVoice, setPickedVoice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playingVoice, setPlayingVoice] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [a, v, p] = await Promise.all([
        apiFetch<AppearanceSummary[]>("/api/v1/catalog/appearances"),
        apiFetch<VoiceSummary[]>("/api/v1/catalog/voices"),
        apiFetch<CharacterProfile>("/api/v1/me/character-profile"),
      ]);
      setAppearances(a.filter((x) => x.status === "READY"));
      setVoices(v.filter((x) => x.status === "READY"));
      setProfile(p);
      // 有 pending 时展示 pending 的选择，否则展示当前生效选择
      setPickedAppearance(p.pending_profile?.appearance_asset_id ?? p.appearance_asset_id);
      setPickedVoice(p.pending_profile?.voice_asset_id ?? p.voice_asset_id);
    } catch (err) {
      setError(err instanceof ApiRequestError ? err.message : "目录加载失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const dirty = useMemo(() => {
    if (!profile) return false;
    const curA = profile.pending_profile?.appearance_asset_id ?? profile.appearance_asset_id;
    const curV = profile.pending_profile?.voice_asset_id ?? profile.voice_asset_id;
    return pickedAppearance !== curA || pickedVoice !== curV;
  }, [profile, pickedAppearance, pickedVoice]);

  async function applySelection() {
    if (!pickedAppearance || !pickedVoice) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      // 原子选择：服务端单事务校验两项资产，一项不合格整体回滚（§5.7）
      const resp = await apiFetch<{ applied: string }>("/api/v1/me/character-profile/selection", {
        method: "PUT",
        body: JSON.stringify({
          appearance_asset_id: pickedAppearance,
          voice_asset_id: pickedVoice,
          apply_mode: "NEXT_SESSION",
        }),
      });
      await load();
      setNotice(
        resp.applied === "NEXT_SESSION"
          ? "已保存，新角色将在下一次会话生效"
          : "已立即生效",
      );
    } catch (err) {
      // 原子回滚：服务端保证不产生半选择状态，这里只需提示
      setError(err instanceof ApiRequestError ? err.message : "选择失败，已回滚为原角色");
    } finally {
      setBusy(false);
    }
  }

  function previewVoice(voice: VoiceSummary) {
    if (!voice.preview_url) return;
    audioRef.current?.pause();
    if (playingVoice === voice.voice_asset_id) {
      setPlayingVoice(null);
      return;
    }
    const audio = new Audio(voice.preview_url);
    audio.onended = () => setPlayingVoice(null);
    audioRef.current = audio;
    setPlayingVoice(voice.voice_asset_id);
    void audio.play().catch(() => setPlayingVoice(null));
  }

  return (
    <div className="library-page">
      <header className="page-header">
        <button className="link" onClick={() => navigate("/chat")}>
          ← 返回对话
        </button>
        <h1>角色库</h1>
        <span className="spacer" />
      </header>

      {profile?.pending_profile && (
        <div className="notice">当前有进行中的会话，新选择将在下一次会话生效（会话快照不可变）</div>
      )}
      {error && <div className="error-text">{error}</div>}
      {notice && <div className="ok-text">{notice}</div>}
      {loading && <div className="hint">加载中…</div>}

      <section>
        <h2>形象</h2>
        <div className="card-grid">
          {appearances.map((a) => (
            <button
              key={a.appearance_asset_id}
              className={`asset-card ${pickedAppearance === a.appearance_asset_id ? "picked" : ""}`}
              onClick={() => setPickedAppearance(a.appearance_asset_id)}
            >
              {a.thumbnail_url ? (
                <img src={a.thumbnail_url} alt={a.name} loading="lazy" />
              ) : (
                <div className="thumb-placeholder">无预览</div>
              )}
              <div className="asset-meta">
                <span className="asset-name">{a.name}</span>
                <span className="badge">{SOURCE_BADGES[a.source_type] ?? a.source_type}</span>
                {a.is_default && <span className="badge default">默认</span>}
              </div>
            </button>
          ))}
        </div>
      </section>

      <section>
        <h2>声音</h2>
        <div className="voice-list">
          {voices.map((v) => (
            <div
              key={v.voice_asset_id}
              className={`voice-row ${pickedVoice === v.voice_asset_id ? "picked" : ""}`}
              onClick={() => setPickedVoice(v.voice_asset_id)}
            >
              <div className="voice-info">
                <span className="asset-name">{v.name}</span>
                <span className="badge">{SOURCE_BADGES[v.source_type] ?? v.source_type}</span>
                {v.is_default && <span className="badge default">默认</span>}
                {v.tags.map((t) => (
                  <span key={t} className="badge tag">
                    {t}
                  </span>
                ))}
              </div>
              {v.preview_url && (
                <button
                  className="link"
                  onClick={(e) => {
                    e.stopPropagation();
                    previewVoice(v);
                  }}
                >
                  {playingVoice === v.voice_asset_id ? "■ 停止" : "▶ 试听"}
                </button>
              )}
            </div>
          ))}
        </div>
      </section>

      <footer className="library-footer">
        <button className="primary" disabled={!dirty || busy || !pickedAppearance || !pickedVoice} onClick={() => void applySelection()}>
          {busy ? "保存中…" : "保存选择"}
        </button>
        <span className="hint">形象与声音一起校验，任一不可用则整体不生效</span>
      </footer>
    </div>
  );
}

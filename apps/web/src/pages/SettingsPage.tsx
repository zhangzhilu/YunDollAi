// 设置页：当前角色信息、人设、系统健康状态、登出（§2.3、§13）

import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiFetch, saveTokens } from "../api/client";
import type { CharacterProfile } from "../api/types";

interface HealthOut {
  status: string;
  checks?: Record<string, string>;
}

export function SettingsPage() {
  const navigate = useNavigate();
  const [profile, setProfile] = useState<CharacterProfile | null>(null);
  const [health, setHealth] = useState<HealthOut | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [p, h] = await Promise.all([
        apiFetch<CharacterProfile>("/api/v1/me/character-profile"),
        apiFetch<HealthOut>("/api/v1/health"),
      ]);
      setProfile(p);
      setHealth(h);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载失败");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function logout() {
    try {
      await apiFetch("/api/v1/auth/logout", { method: "POST" });
    } catch {
      // 登出失败也清本地凭据
    }
    saveTokens(null);
    navigate("/login", { replace: true });
  }

  return (
    <div className="settings-page">
      <header className="page-header">
        <button className="link" onClick={() => navigate("/chat")}>
          ← 返回对话
        </button>
        <h1>设置</h1>
        <span className="spacer" />
      </header>

      {error && <div className="error-text">{error}</div>}

      {profile && (
        <section className="settings-card">
          <h2>当前角色</h2>
          <dl>
            <dt>形象资产</dt>
            <dd>
              {profile.appearance_asset_id} (v{profile.appearance_version})
            </dd>
            <dt>声音资产</dt>
            <dd>
              {profile.voice_asset_id} (v{profile.voice_version})
            </dd>
            {profile.pending_profile && (
              <>
                <dt>待生效</dt>
                <dd className="notice-inline">新选择将在下一次会话生效</dd>
              </>
            )}
          </dl>
          <button className="link" onClick={() => navigate("/library")}>
            前往角色库更换 →
          </button>
        </section>
      )}

      {health && (
        <section className="settings-card">
          <h2>系统状态</h2>
          <p className={health.status === "ready" ? "ok-text" : "error-text"}>
            {health.status === "ready" ? "✓ 一切正常" : `⚠ ${health.status}`}
          </p>
          {health.checks && (
            <dl>
              {Object.entries(health.checks).map(([k, v]) => (
                <div key={k} className="health-row">
                  <dt>{k}</dt>
                  <dd>{v}</dd>
                </div>
              ))}
            </dl>
          )}
        </section>
      )}

      <section className="settings-card">
        <button className="danger" onClick={() => void logout()}>
          退出登录
        </button>
      </section>
    </div>
  );
}

// 登录/注册页：首次登录自动绑定默认角色，直接进入对话（§2.3）

import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { apiFetch, saveTokens } from "../api/client";
import type { TokenPair } from "../api/types";

export function LoginPage() {
  const navigate = useNavigate();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit() {
    setBusy(true);
    setError(null);
    try {
      const tokens = await apiFetch<TokenPair>(`/api/v1/auth/${mode}`, {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      saveTokens(tokens);
      navigate("/chat", { replace: true });
    } catch (err) {
      setError(err instanceof Error ? err.message : "登录失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="login-page">
      <div className="login-card">
        <h1>YunDoll</h1>
        <p className="slogan">你的数字伙伴，随时都在</p>
        <input
          placeholder="用户名"
          value={username}
          autoComplete="username"
          onChange={(e) => setUsername(e.target.value)}
        />
        <input
          placeholder="密码（至少 8 位）"
          type="password"
          value={password}
          autoComplete={mode === "login" ? "current-password" : "new-password"}
          onChange={(e) => setPassword(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && void submit()}
        />
        {error && <div className="error-text">{error}</div>}
        <button disabled={busy || username.length < 3 || password.length < 8} onClick={() => void submit()}>
          {mode === "login" ? "登录" : "注册并开始"}
        </button>
        <button className="link" onClick={() => setMode(mode === "login" ? "register" : "login")}>
          {mode === "login" ? "没有账号？注册" : "已有账号？登录"}
        </button>
        <p className="hint">首次使用无需任何设置，默认角色直接开始对话</p>
      </div>
    </div>
  );
}

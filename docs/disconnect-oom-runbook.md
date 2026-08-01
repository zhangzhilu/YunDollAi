# 掉线 / OOM 排查手册（开发容器）

> 2026-08-01 整理。适用环境：开发容器（PID1=tini，supervisord 是唯一进程管理器，无 systemd / cron / iproute2，文件系统持久）。
> 相关文件：`scripts/start_all.sh`（幂等手动拉起）、`deploy/yundoll.supervisor.conf`（自启源文件）。

## 1. 背景与结论

- **现象**：此前多次"开机几分钟就掉线"。
- **判断**：用户以「无 GPU / 仅 4GB 内存」的小配置开机时，开机自启会拉起全链路，LiveAct 加载即占数 GB，几分钟内必然 OOM → 容器整机重启，表现为掉线。
- **处置（2026-08-01 用户拍板）**：**开机自启已禁用**。`/etc/supervisor/conf.d/yundoll.conf` 已删除并 `supervisorctl update`（supervisor 现只剩 filebrowser + jupyterlab），repo 内 `deploy/yundoll.supervisor.conf` 源文件未动。

## 2. 掉线分两档

| 档位 | 影响面 | 判别 |
| --- | --- | --- |
| SSH 断开 | 只杀非 setsid 的前台进程（speech-up / liveact-up 的 Makefile 已 setsid 免疫；API / vite 没有） | 重连后 `uptime` 是长的 |
| 容器整机重启 | 全灭（所有进程死，文件系统持久，连 /tmp 都在） | 重连后 `uptime` 只有几分钟 |

## 3. 自启的禁用与恢复

```bash
# 禁用（当前状态）
rm /etc/supervisor/conf.d/yundoll.conf && supervisorctl reread && supervisorctl update

# 恢复（仅限 GPU + 大内存实例）
cp /root/YunDollAi/deploy/yundoll.supervisor.conf /etc/supervisor/conf.d/yundoll.conf \
  && supervisorctl reread && supervisorctl update

# 手动拉起全链路（幂等，随时可用）
bash /root/YunDollAi/scripts/start_all.sh
```

⚠️ **无 GPU / 小内存实例上绝不要恢复自启**（LiveAct 加载即 OOM 重启）。supervisor 注册脚本秒退显示 EXITED 是正常的——服务故意由 setsid 托管，不归 supervisor 管。

## 4. 五步排查计划（重启回双 RTX 5090 + 128GB 后按序执行）

1. **验证环境**
   - `uptime` / `free -h`（应 128GB）/ `nvidia-smi`（双 5090）
   - `ls /etc/supervisor/conf.d/`——确认 `yundoll.conf` 没被平台还原；若还原，立刻再删并杀掉正在加载的 LiveAct
   - `supervisorctl status`
2. **空载观察 ~10 分钟**：什么都不拉。空载也掉线 = 平台/硬件问题，与服务无关，直接找平台客服。
3. **挂内存监控留证据**（文件持久，机器真死了重开后能看死亡前的内存曲线定位凶手）：
   ```bash
   nohup bash -c 'while true; do { date +%T; free -m | head -2; nvidia-smi --query-gpu=memory.used --format=csv,noheader; echo ---; } >> /root/memwatch.log; sleep 5; done' &
   ```
4. **分级拉起，每级之间观察几分钟内存曲线**：
   `make speech-up`（轻，ASR+TTS ~9.7GB 显存）→ `make -C /root/YunDollAi liveact-up`（重：25.3GB/卡显存 + T5 在 CPU 内存；预热 2.5-4 分钟是内存爬坡期，盯紧，等 `curl 127.0.0.1:10098/health` ready）→ `make seed && make dev` + vite。
   哪一级把机器打死，凶手就在哪一级。
5. **闭环**：若 128GB 全链路稳定不再掉线 → 此前的掉线 = 小内存配置下自启 OOM，问题闭环；再与用户商量是否恢复 GPU 实例的自启。

## 5. 操作要点（排查期踩过的坑）

- pkill 必须用括号模式防自杀：`pkill -f '[u]vicorn'`；pkill 与重启命令不能写在同一条复合命令里（cmdline 含服务名会自杀，exit 144），必须分两次调用。
- `liveact-down` 必须 TERM 后 KILL 扫尾（error 态 rank0 挂在 `Event().wait()` 不吃 SIGTERM）。
- `make seed` / `make dev` 必须加 `PYTHON=/usr/local/miniconda3/envs/yundoll/bin/python`（新 shell 默认 conda py312 缺依赖）。
- make 命令用 `make -C /root/YunDollAi` 保险（shell cwd 可能被重置）。
- vite 必须 `npm run dev -- --host`，否则只绑 IPv6 localhost，127.0.0.1:5173 拒绝连接。
- 后台起服务：`setsid nohup ... & disown`。
- 容器无 iproute2，端口探测用 bash 内建：`(exec 3<>/dev/tcp/127.0.0.1/$port)`。
- flock 的 fd 会被 setsid 子进程继承而长期持锁，spawn 命令必须带 `9>&-`（start_all.sh 已修复；锁文件可用 `YUNDOLL_START_ALL_LOCK` 覆盖便于测试）。

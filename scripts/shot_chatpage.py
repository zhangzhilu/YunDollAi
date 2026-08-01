# 对话页视觉验证截图：注入 token → /chat → 等会话与素材就绪 → 截图
# 用法: /usr/local/miniconda3/envs/yundoll/bin/python scripts/shot_chatpage.py [out.png] [wait_s]
import json
import sys
import time

from playwright.sync_api import sync_playwright

out = sys.argv[1] if len(sys.argv) > 1 else "/tmp/chatpage.png"
wait_s = float(sys.argv[2]) if len(sys.argv) > 2 else 12
tokens = json.load(open("/tmp/shot_tokens.json"))

with sync_playwright() as p:
    browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
    page = browser.new_page(viewport={"width": 1600, "height": 900})
    page.goto("http://127.0.0.1:5173/login")
    page.evaluate(
        "(t) => localStorage.setItem('yundoll.tokens', JSON.stringify(t))", tokens
    )
    page.goto("http://127.0.0.1:5173/chat")
    page.wait_for_timeout(int(wait_s * 1000))  # 会话创建 + 状态素材 + 首帧
    page.screenshot(path=out)
    # 再抓一张手机窄屏
    page2 = browser.new_page(viewport={"width": 390, "height": 844})
    page2.goto("http://127.0.0.1:5173/login")
    page2.evaluate("(t) => localStorage.setItem('yundoll.tokens', JSON.stringify(t))", tokens)
    page2.goto("http://127.0.0.1:5173/chat")
    page2.wait_for_timeout(int(wait_s * 1000))
    page2.screenshot(path=out.replace(".png", "_mobile.png"))
    browser.close()
print("saved:", out)

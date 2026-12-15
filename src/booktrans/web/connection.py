"""The Test button of each provider: does the stored key, or the signed-in Claude plan, work?

DeepSeek and OpenRouter are asked for their account endpoints, which cost nothing. Claude is asked
only whether `claude` is signed in; no message is sent, so no plan allowance is used.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile

import httpx

from ..providers import claude_cli, deepseek, openrouter
from ..secrets import get_key, redact


def _http(provider: str, url: str, name: str) -> dict:
    key = get_key(provider)
    if not key:
        return {"ok": False, "message": f"Chưa có khóa {name}. Nhập khóa rồi thử lại."}
    try:
        resp = httpx.get(url, headers={"Authorization": f"Bearer {key}"}, timeout=20.0)
    except httpx.HTTPError as exc:
        return {"ok": False, "message": redact(f"Không kết nối được tới {name}: {exc}")}
    if resp.status_code == 200:
        return {"ok": True, "message": f"Kết nối {name} được; khóa hợp lệ."}
    if resp.status_code in (401, 403):
        return {"ok": False, "message": f"{name} từ chối khóa (HTTP {resp.status_code}). Kiểm tra lại khóa."}
    return {"ok": False, "message": redact(f"{name} trả lỗi HTTP {resp.status_code}: {resp.text[:200]}")}


def test_deepseek() -> dict:
    base = os.environ.get("BOOKTRANS_DEEPSEEK_URL") or deepseek.BASE_URL
    return _http("deepseek", f"{base.rstrip('/')}/user/balance", "DeepSeek")


def test_openrouter() -> dict:
    base = os.environ.get("BOOKTRANS_OPENROUTER_URL") or openrouter.BASE_URL
    return _http("openrouter", f"{base.rstrip('/')}/key", "OpenRouter")


def test_claude() -> dict:
    exe = shutil.which("claude")
    if not exe:
        return {"ok": False, "message": "Không thấy chương trình `claude` trên máy. Cài Claude Code rồi đăng nhập."}
    env = {k: v for k, v in os.environ.items() if not claude_cli._bills_elsewhere(k)}
    with tempfile.TemporaryDirectory() as cwd:
        try:
            proc = subprocess.run([exe, "auth", "status", "--json"], capture_output=True, text=True,
                                  timeout=30, cwd=cwd, env=env)
        except (subprocess.TimeoutExpired, OSError) as exc:
            return {"ok": False, "message": f"Không chạy được `claude`: {exc}"}
    try:
        logged_in = json.loads(proc.stdout).get("loggedIn", proc.returncode == 0)
    except (ValueError, AttributeError):
        logged_in = proc.returncode == 0
    if proc.returncode == 0 and logged_in:
        return {"ok": True, "message": "`claude` đã đăng nhập; dịch sẽ dùng hạn mức gói của bạn."}
    return {"ok": False, "message": "`claude` chưa đăng nhập. Chạy `claude` trong Terminal và đăng nhập, rồi thử lại."}


TESTS = {"deepseek": test_deepseek, "openrouter": test_openrouter, "claude": test_claude}

#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import socket
import threading
import time
import urllib.error
import urllib.request
import webbrowser

import uvicorn

from app import config


def _check_host(host: str) -> str:
    return "127.0.0.1" if host in ("0.0.0.0", "::", "") else host


def _is_our_server_running(host: str, port: int, timeout: float = 1.2) -> bool:
    check_host = _check_host(host)
    url = f"http://{check_host}:{port}/api/system/info"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            if resp.status != 200:
                return False
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            return isinstance(data, dict) and "encoders" in data
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return False


def _is_port_in_use(host: str, port: int) -> bool:
    check_host = _check_host(host)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex((check_host, port)) == 0


def _pick_available_port(host: str, preferred_port: int) -> int:
    if not _is_port_in_use(host, preferred_port):
        return preferred_port
    for candidate in range(preferred_port + 1, preferred_port + 20):
        if not _is_port_in_use(host, candidate):
            return candidate
    return preferred_port


def _open_browser_when_ready(host: str, port: int, url: str) -> None:
    def _worker() -> None:
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            if _is_our_server_running(host, port, timeout=0.8):
                webbrowser.open(url)
                return
            time.sleep(0.25)

    threading.Thread(target=_worker, daemon=True).start()


def main() -> None:
    parser = argparse.ArgumentParser(description="启动教学视频批量水印工具")
    parser.add_argument("--host", default=config.HOST, help="监听地址 (默认 127.0.0.1)")
    parser.add_argument("--port", type=int, default=config.PORT, help="监听端口 (默认 8000)")
    parser.add_argument(
        "--no-browser", action="store_true", help="启动后不自动打开浏览器"
    )
    args = parser.parse_args()

    # If the tool is already running on the target port, just open the browser instead of failing
    if _is_our_server_running(args.host, args.port):
        url = f"http://{_check_host(args.host)}:{args.port}"
        print(f"\n检测到教学视频批量水印工具已在运行：{url}")
        if not args.no_browser:
            print("正在为您直接打开浏览器页面...")
            webbrowser.open(url)
        return

    port = _pick_available_port(args.host, args.port)
    if port != args.port:
        print(f"提示：端口 {args.port} 已被其他程序占用，已自动切换至端口 {port}。")

    url = f"http://{_check_host(args.host)}:{port}"
    print("=" * 56)
    print("  教学视频批量水印工具 正在启动...")
    print(f"  访问地址：{url}")
    print("  提示：使用期间请勿关闭本窗口（可最小化），不用时关闭即可停止。")
    print("=" * 56)

    if not args.no_browser:
        _open_browser_when_ready(args.host, port, url)

    uvicorn.run("app.main:app", host=args.host, port=port, reload=False)


if __name__ == "__main__":
    main()

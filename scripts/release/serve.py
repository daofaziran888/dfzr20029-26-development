#!/usr/bin/env python3
"""发布产物静态服务器：落实“依赖 / 业务资源”各自的缓存契约。

两种模式：
  --repo <dir>   发布仓库模式：每个请求读取 <repo>/CURRENT，
                 从 releases/<releaseId>/ 提供产物；publish/rollback
                 切换 CURRENT 后立即生效，无需重启。
  --root <dir>   单产物模式：直接服务一次构建的 dist（核验前后两份产物时可用）。

缓存策略（与 backend/app/frontend_static.py 保持一致）：
  /index.html、/release-manifest.json、/manifest.json、/desk/*  -> no-cache
  /assets/<name>-<hash>.js|css                                -> immutable 一年

  - 无扩展名的前端路由（如 /source）回退 index.html；
  - 带扩展名但不存在的资源（如回滚后失效的旧 business 哈希文件）返回 404，
    供前端按资源清单恢复；
  - /api/* 反向代理到 --api-target（默认 http://127.0.0.1:8000），
    使浏览器升级访问可以使用单一源站。

用法：
    python3 serve.py --repo /workspace/release-repo --port 8080
    python3 serve.py --root /tmp/dist-a --port 8081
"""
from __future__ import annotations

import argparse
import http.client
import json
import mimetypes
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CONTENT_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".mjs": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".woff2": "font/woff2",
}

_proxy_lock = threading.Lock()


def cache_control_for(path: str) -> str:
    name = Path(path).name
    if path.startswith("/desk/"):
        return "no-cache"
    if name in ("index.html", "release-manifest.json", "manifest.json") or path.endswith(".html"):
        return "no-cache"
    if path.startswith("/assets/") and "-" in Path(name).stem:
        return "public, max-age=31536000, immutable"
    return "no-cache"


class ReleaseHandler(BaseHTTPRequestHandler):
    server_version = "SentimentReleaseServer/1.0"
    protocol_version = "HTTP/1.1"

    # ---- 工具 ---------------------------------------------------------
    def log_message(self, fmt: str, *args) -> None:  # 统一带前缀输出
        sys.stdout.write(f"[serve] {self.address_string()} {fmt % args}\n")
        sys.stdout.flush()

    @property
    def repo(self) -> Path | None:
        return Path(self.server.repo) if getattr(self.server, "repo", None) else None  # type: ignore[attr-defined]

    @property
    def root(self) -> Path | None:
        return Path(self.server.root) if getattr(self.server, "root", None) else None  # type: ignore[attr-defined]

    def current_release(self) -> tuple[Path, str] | None:
        if self.root is not None:
            return self.root.resolve(), self.root.name
        repo = self.repo
        if repo is None:
            return None
        current_file = repo / "CURRENT"
        try:
            release_id = current_file.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        release_dir = (repo / "releases" / release_id).resolve()
        return release_dir, release_id

    def send_bytes(self, status: int, body: bytes, content_type: str, headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_bytes(status, body, "application/json; charset=utf-8")

    # ---- /api 反向代理 -------------------------------------------------
    def proxy_api(self, parsed: urllib.parse.SplitResult) -> None:
        target = urllib.parse.urlparse(self.server.api_target)  # type: ignore[attr-defined]
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        forward_headers = {
            key: value
            for key, value in self.headers.items()
            if key.lower() not in ("host", "connection", "content-length", "accept-encoding")
        }
        forward_headers["Host"] = target.netloc
        try:
            conn = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=30)
            conn.request(self.command, parsed.path + (f"?{parsed.query}" if parsed.query else ""), body=body, headers=forward_headers)
            resp = conn.getresponse()
            data = resp.read()
        except (OSError, http.client.HTTPException) as exc:
            self.send_json(502, {"detail": f"API 代理失败: {exc}"})
            return

        self.send_response(resp.status)
        content_type = resp.getheader("Content-Type") or "application/json; charset=utf-8"
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        for hop in ("Transfer-Encoding", "Connection", "Content-Encoding"):
            if resp.getheader(hop):
                continue
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)
        conn.close()

    # ---- 发布状态探针 ---------------------------------------------------
    def handle_release_state(self) -> bool:
        if self.path.split("?", 1)[0] != "/__release/state":
            return False
        current = self.current_release()
        if current is None:
            self.send_json(503, {"ok": False, "error": "no current release"})
            return True
        release_dir, release_id = current
        manifest = {}
        manifest_path = release_dir / "release-manifest.json"
        if manifest_path.is_file():
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                manifest = {}
        self.send_json(200, {"ok": True, "releaseId": release_id, "manifest": manifest})
        return True

    # ---- 静态资源 -------------------------------------------------------
    def serve_static(self, parsed: urllib.parse.SplitResult) -> None:
        current = self.current_release()
        if current is None:
            self.send_json(503, {"ok": False, "error": "release not configured"})
            return
        release_dir, release_id = current
        if not release_dir.is_dir():
            self.send_json(503, {"ok": False, "error": f"release dir missing: {release_id}"})
            return

        rel_path = urllib.parse.unquote(parsed.path.lstrip("/"))
        if rel_path == "":
            rel_path = "index.html"
        candidate = (release_dir / rel_path).resolve()
        try:
            candidate.relative_to(release_dir)
        except ValueError:
            self.send_bytes(403, b"forbidden", "text/plain; charset=utf-8")
            return

        if candidate.is_file():
            data = candidate.read_bytes()
            content_type = CONTENT_TYPES.get(candidate.suffix.lower()) or mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
            headers = {
                "Cache-Control": cache_control_for(parsed.path),
                "X-Release-Id": release_id,
                "X-Cache-Contract": cache_control_for(parsed.path),
            }
            self.send_bytes(200, data, content_type, headers)
            self.log_message(
                '%s %s -> 200 %s rel=%s cache="%s"',
                self.command,
                parsed.path,
                candidate.relative_to(release_dir),
                release_id,
                headers["Cache-Control"],
            )
            return

        # 无扩展名的客户端路由（/source、/crawl ...）回退入口 HTML。
        if Path(rel_path).suffix == "":
            index = release_dir / "index.html"
            if index.is_file():
                data = index.read_bytes()
                self.send_bytes(
                    200,
                    data,
                    "text/html; charset=utf-8",
                    {"Cache-Control": "no-cache", "X-Release-Id": release_id},
                )
                self.log_message("%s %s -> SPA index.html rel=%s", self.command, parsed.path, release_id)
                return

        # 带扩展名的资源缺失：保留 404，让旧页面按清单恢复。
        body = f"resource not found in release {release_id}: {parsed.path}".encode("utf-8")
        self.send_bytes(404, body, "text/plain; charset=utf-8", {"X-Release-Id": release_id})
        self.log_message("%s %s -> 404 rel=%s", self.command, parsed.path, release_id)

    # ---- HTTP 方法 ------------------------------------------------------
    def _handle(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self.proxy_api(parsed)
            return
        if self.handle_release_state():
            return
        self.serve_static(parsed)

    def do_GET(self) -> None:
        self._handle()

    def do_HEAD(self) -> None:
        self._handle()

    def do_POST(self) -> None:
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path.startswith("/api/"):
            self.proxy_api(parsed)
            return
        self.send_bytes(405, b"method not allowed", "text/plain; charset=utf-8")

    def do_PUT(self) -> None:
        self.do_POST()

    def do_DELETE(self) -> None:
        self.do_POST()


def main() -> int:
    parser = argparse.ArgumentParser(description="发布产物缓存契约服务器")
    parser.add_argument("--repo", default="/workspace/release-repo")
    parser.add_argument("--root", default=None, help="单产物目录（与 --repo 二选一）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--api-target", default="http://127.0.0.1:8000")
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), ReleaseHandler)
    server.repo = None if args.root else str(Path(args.repo).resolve())  # type: ignore[attr-defined]
    server.root = Path(args.root).resolve() if args.root else None  # type: ignore[attr-defined]
    server.api_target = args.api_target  # type: ignore[attr-defined]

    mode = f"root={server.root}" if server.root else f"repo={server.repo} (CURRENT 实时生效)"
    print(f"[serve] 发布服务器监听 http://{args.host}:{args.port} 模式: {mode}", flush=True)
    print(f"[serve] /api 代理到 {args.api_target}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[serve] 停止", flush=True)
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

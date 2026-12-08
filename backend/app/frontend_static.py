"""生产构建产物的静态托管：为哈希资源与清单设置各自的缓存契约。

仅当 frontend/dist 存在（或通过 FRONTEND_DIST 指定）且未显式关闭
（SERVE_FRONTEND=0）时挂载。开发时仍由 Vite dev server 提供前端，
后端只负责 /api；后端镜像里没有 frontend/dist，因此容器行为不变。
"""
from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import FileResponse
from starlette.staticfiles import StaticFiles

# backend/app/frontend_static.py -> 仓库根目录是上两级。
DEFAULT_DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"


def cache_control_for(path: str) -> str:
    if path.endswith(".html") or path.endswith("release-manifest.json") or path.endswith("manifest.json"):
        # 入口 HTML 与资源清单必须每次重新校验，发布切换才能即时可见。
        return "no-cache"
    if "/assets/" in path and "-" in Path(path).stem:
        # 带内容哈希的依赖/业务资源：内容不可变，可长期强缓存。
        return "public, max-age=31536000, immutable"
    return "no-cache"


class ReleaseStaticFiles(StaticFiles):
    """静态文件响应附加缓存契约；无扩展名的前端路由回退到 index.html。

    带扩展名但已不存在的资源（例如回滚后失效的旧 business 哈希文件）
    保持 404，交由前端按资源清单恢复。
    """

    async def get_response(self, path: str, scope) -> FileResponse:  # type: ignore[override]
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code == 404 and scope.get("method") == "GET" and "." not in Path(path).name:
                index = Path(str(self.directory)) / "index.html"
                if index.is_file():
                    fallback = FileResponse(str(index), media_type="text/html; charset=utf-8")
                    fallback.headers["Cache-Control"] = cache_control_for("/index.html")
                    return fallback
            raise
        response.headers["Cache-Control"] = cache_control_for(f"/{path}")
        return response


def mount_frontend_dist(app: FastAPI) -> Path | None:
    if os.environ.get("SERVE_FRONTEND", "1").lower() in ("0", "false", "off"):
        return None
    dist = (
        Path(os.environ["FRONTEND_DIST"]).resolve()
        if os.environ.get("FRONTEND_DIST")
        else DEFAULT_DIST
    )
    if not (dist.is_dir() and (dist / "index.html").is_file()):
        return None
    # 必须在所有 /api 路由注册之后挂载到根路径；API 路由优先匹配。
    app.mount("/", ReleaseStaticFiles(directory=str(dist), html=True), name="frontend")
    return dist

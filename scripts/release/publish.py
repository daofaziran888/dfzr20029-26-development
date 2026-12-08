#!/usr/bin/env python3
"""发布脚本：把一次前端生产构建同步到发布仓库并原子切换当前版本。

目录约定：

    <repo>/
      CURRENT                 # 纯文本，当前发布的 releaseId（原子替换）
      history.json            # 发布历史（只读记录）
      releases/<releaseId>/   # 该次构建的完整产物（含 release-manifest.json）

发布回滚由 rollback.py 把 CURRENT 指回某个已存在的 releaseId；
每个 release 目录里的资源清单是该版本的只读契约，不会被后续发布改写。

用法：
    python3 publish.py <releaseId> [--dist ../frontend/dist] [--repo ./release-repo]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def main() -> int:
    parser = argparse.ArgumentParser(description="发布前端生产产物到发布仓库")
    parser.add_argument("release_id", help="本次发布的唯一标识，例如 rel-20261208-ops-fix")
    parser.add_argument("--dist", default="/workspace/frontend/dist", help="构建产物目录")
    parser.add_argument("--repo", default="/workspace/release-repo", help="发布仓库根目录")
    args = parser.parse_args()

    dist = Path(args.dist).expanduser().resolve()
    repo = Path(args.repo).expanduser().resolve()

    if not (dist / "index.html").is_file():
        print(f"[publish] 缺少 {dist / 'index.html'}，请先在 frontend 执行 npm run build", file=sys.stderr)
        return 2
    manifest_path = dist / "release-manifest.json"
    if not manifest_path.is_file():
        print(f"[publish] 缺少 {manifest_path}，当前 vite 配置应生成资源清单", file=sys.stderr)
        return 2

    release_dir = repo / "releases" / args.release_id
    if release_dir.exists():
        shutil.rmtree(release_dir)
    release_dir.parent.mkdir(parents=True, exist_ok=True)
    repo.mkdir(parents=True, exist_ok=True)
    shutil.copytree(dist, release_dir)

    # 发布历史（追加记录，不改写旧条目）。
    history_path = repo / "history.json"
    try:
        history = json.loads(history_path.read_text(encoding="utf-8"))
        if not isinstance(history, dict) or not isinstance(history.get("releases"), list):
            history = {"releases": []}
    except (FileNotFoundError, json.JSONDecodeError):
        history = {"releases": []}

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    history["releases"].append(
        {
            "releaseId": args.release_id,
            "publishedAt": now_iso(),
            "sourceReleaseId": manifest.get("releaseId"),
            "builtAt": manifest.get("builtAt"),
            "business": (manifest.get("resources") or {}).get("business", {}).get("file"),
            "framework": (manifest.get("resources") or {}).get("framework", {}).get("file"),
        }
    )
    history_path.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")

    # 原子切换 CURRENT：先写临时文件再 os.replace，避免服务读到半个指针。
    current_tmp = repo / "CURRENT.tmp"
    current_tmp.write_text(args.release_id + "\n", encoding="utf-8")
    os.replace(current_tmp, repo / "CURRENT")

    print(f"[publish] {args.release_id}")
    print(f"[publish] 产物目录: {release_dir}")
    print(f"[publish] CURRENT -> {args.release_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

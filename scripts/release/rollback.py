#!/usr/bin/env python3
"""回滚脚本：把发布仓库的 CURRENT 指针切回某个已存在的发布版本。

不删除、不重写任何 release 目录，因此目标版本的只读资源清单与
其哈希资源保持原样；正在访问旧版本的页面仍可按清单恢复。

用法：
    python3 rollback.py <releaseId> [--repo ./release-repo]
    python3 rollback.py --previous [--repo ./release-repo]   # 切回历史中的上一个版本
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


def read_current(repo: Path) -> str | None:
    path = repo / "CURRENT"
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8").strip() or None


def main() -> int:
    parser = argparse.ArgumentParser(description="回滚 CURRENT 指针到指定发布")
    parser.add_argument("release_id", nargs="?", help="目标 releaseId")
    parser.add_argument("--previous", action="store_true", help="回退到发布历史中的上一个版本")
    parser.add_argument("--repo", default="/workspace/release-repo", help="发布仓库根目录")
    args = parser.parse_args()

    repo = Path(args.repo).expanduser().resolve()
    current = read_current(repo)

    target = args.release_id
    if args.previous:
        history_path = repo / "history.json"
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
            ids = [item["releaseId"] for item in history.get("releases", [])]
        except (FileNotFoundError, json.JSONDecodeError, KeyError):
            ids = []
        # 从后往前找第一个不等于当前版本的已发布版本。
        target = next((rid for rid in reversed(ids) if rid != current), None)
        if not target:
            print("[rollback] 没有可回退的历史版本", file=sys.stderr)
            return 2

    if not target:
        parser.error("需要提供 releaseId，或使用 --previous")

    release_dir = repo / "releases" / target
    if not (release_dir / "index.html").is_file():
        print(f"[rollback] 目标版本不存在或产物不完整: {release_dir}", file=sys.stderr)
        return 2

    tmp = repo / "CURRENT.tmp"
    tmp.write_text(target + "\n", encoding="utf-8")
    os.replace(tmp, repo / "CURRENT")
    print(f"[rollback] CURRENT: {current} -> {target}")
    print(f"[rollback] 只读清单: {release_dir / 'release-manifest.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

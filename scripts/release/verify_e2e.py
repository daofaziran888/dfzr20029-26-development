#!/usr/bin/env python3
"""端到端核验：仅改信息源说明文案的两次生产构建 + 带缓存浏览器升级 + 回滚恢复。

用 /opt/fe29-browser/bin/python（已装 playwright 1.56）与系统 Chromium 运行：
    /opt/fe29-browser/bin/python /workspace/scripts/release/verify_e2e.py

核验内容对应任务要求：
  1. 同一工具链下只改 source 模块一句说明，构建 A/B 两份生产产物；
  2. 持久化浏览器配置（真实磁盘缓存）先访问 A：新会话显示旧说明、
     发布版本标记为 e2e-a，并打开登记表填好；
  3. 发布 B 后，旧 A 页面不刷新直接提交登记表 -> 回执与发起版本均为 e2e-a；
  4. 同缓存新页面访问 B -> 显示新说明、版本 e2e-b；
     framework  chunk 文件名/字节两版一致且 B 加载时命中磁盘缓存、不重新传输；
     新说明只出现在 business chunk；
  5. B 会话再登记一条 -> 回执/发起版本 e2e-b；
  6. 回滚 CURRENT 到 A：B 的旧 business 哈希资源 404，清单回到 A；
     B 页面运行时按清单恢复并重新领取 A 的 business 资源（旧说明）。
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

WORKSPACE = Path(os.environ.get("TASK_WORKSPACE", "/workspace"))
FRONTEND = WORKSPACE / "frontend"
MODULES_TS = FRONTEND / "src" / "data" / "modules.ts"
BACKEND_DIR = WORKSPACE / "backend"
BACKEND_UVICORN = BACKEND_DIR / ".venv" / "bin" / "uvicorn"
SCRIPTS = WORKSPACE / "scripts" / "release"
CHROMIUM = os.environ.get("CHROMIUM_EXECUTABLE", "/usr/bin/chromium")
PLAYWRIGHT_PY = "/opt/fe29-browser/bin/python"

API_PORT = int(os.environ.get("E2E_API_PORT", "8123"))
WEB_PORT = int(os.environ.get("E2E_WEB_PORT", "8124"))
API_TARGET = f"http://127.0.0.1:{API_PORT}"
WEB_BASE = f"http://127.0.0.1:{WEB_PORT}"

RELEASE_A = "e2e-a"
RELEASE_B = "e2e-b"
OLD_DESC = "配置舆情监控信息来源。"
NEW_DESC_MARKER = "E2E-UPDATE-7f3a"
NEW_DESC = f"配置舆情监控信息来源；信息源口径以本次更正说明为准（{NEW_DESC_MARKER}）。"

ROOT = Path(tempfile.mkdtemp(prefix="sentiment-release-e2e-"))
REPO = ROOT / "repo"
PROFILE = ROOT / "browser-profile"
SERVER_LOG = ROOT / "serve.log"
BACKEND_LOG = ROOT / "backend.log"

checks: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    checks.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if detail else ""), flush=True)
    return bool(ok)


def wait_http(url: str, expect_json: dict | None = None, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                body = resp.read()
                data = json.loads(body.decode("utf-8")) if body else {}
                if expect_json is None or all(data.get(k) == v for k, v in expect_json.items()):
                    return data
        except (OSError, urllib.error.URLError, json.JSONDecodeError) as exc:
            last = exc
            time.sleep(0.4)
    raise RuntimeError(f"等待 {url} 就绪失败: {last}")


def http_status(url: str) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers.items()), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()), exc.read()


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, log: Path | None = None) -> subprocess.CompletedProcess:
    print(f"[run] {' '.join(cmd)} (cwd={cwd})", flush=True)
    if log is not None:
        with open(log, "wb") as fh:
            return subprocess.run(cmd, cwd=str(cwd), env=env, stdout=fh, stderr=subprocess.STDOUT, check=False)
    return subprocess.run(cmd, cwd=str(cwd), env=env, capture_output=True, text=True, check=False)


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) != 0


def patch_desc(new_text: str) -> str:
    original = MODULES_TS.read_text(encoding="utf-8")
    old_line = f'desc: "{OLD_DESC}",'
    new_line = f'desc: "{new_text}",'
    if original.count(old_line) != 1:
        raise RuntimeError(f"未找到唯一的原始信息源说明行（count={original.count(old_line)}）")
    MODULES_TS.write_text(original.replace(old_line, new_line), encoding="utf-8")
    return original


def restore_desc(original: str | None) -> None:
    if original is not None:
        MODULES_TS.write_text(original, encoding="utf-8")
        print("[cleanup] 已恢复 modules.ts 原始说明文案", flush=True)


def build_release(release_id: str) -> None:
    env = os.environ.copy()
    env["RELEASE_ID"] = release_id
    env["PATH"] = "/usr/local/bin:/usr/bin:/bin:" + env.get("PATH", "")
    result = run(["npm", "run", "build"], cwd=FRONTEND, env=env)
    if result.returncode != 0:
        print(result.stdout[-4000:] if result.stdout else "")
        print(result.stderr[-4000:] if result.stderr else "")
        raise RuntimeError(f"构建 {release_id} 失败")
    manifest = FRONTEND / "dist" / "release-manifest.json"
    if not manifest.is_file():
        raise RuntimeError("构建产物缺少 release-manifest.json")


def publish(release_id: str) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "publish.py"), release_id, "--repo", str(REPO)],
        capture_output=True, text=True, check=False,
    )
    print(result.stdout.strip())
    if result.returncode != 0:
        print(result.stderr)
        raise RuntimeError(f"发布 {release_id} 失败")


def rollback(release_id: str) -> None:
    result = subprocess.run(
        [sys.executable, str(SCRIPTS / "rollback.py"), release_id, "--repo", str(REPO)],
        capture_output=True, text=True, check=False,
    )
    print(result.stdout.strip())
    if result.returncode != 0:
        print(result.stderr)
        raise RuntimeError(f"回滚到 {release_id} 失败")


def read_manifest(release_id: str) -> dict:
    return json.loads((REPO / "releases" / release_id / "release-manifest.json").read_text(encoding="utf-8"))


def main() -> int:
    original_source: str | None = None
    backend_proc: subprocess.Popen | None = None
    server_proc: subprocess.Popen | None = None
    browser = None
    context = None
    try:
        print(f"[setup] 临时目录: {ROOT}", flush=True)
        REPO.mkdir(parents=True, exist_ok=True)

        if not port_free(API_PORT) or not port_free(WEB_PORT):
            raise RuntimeError(f"端口 {API_PORT}/{WEB_PORT} 被占用，请调整 E2E_API_PORT/E2E_WEB_PORT")

        # ---- 后端（新代码：回执携带 release 字段） ---------------------
        if not BACKEND_UVICORN.is_file():
            raise RuntimeError(f"缺少后端虚拟环境 uvicorn: {BACKEND_UVICORN}")
        backend_log_fh = open(BACKEND_LOG, "wb")
        backend_env = os.environ.copy()
        backend_env["PATH"] = str(BACKEND_DIR / ".venv" / "bin") + ":/usr/local/bin:/usr/bin:/bin"
        backend_proc = subprocess.Popen(
            [str(BACKEND_UVICORN), "app.main:app", "--host", "127.0.0.1", "--port", str(API_PORT)],
            cwd=str(BACKEND_DIR), env=backend_env, stdout=backend_log_fh, stderr=subprocess.STDOUT,
        )
        wait_http(f"{API_TARGET}/api/health", expect_json={"ok": True}, timeout=40)
        check("后端健康检查", True, f"{API_TARGET}/api/health")

        # ---- 构建并发布 A（原始说明） ---------------------------------
        build_release(RELEASE_A)
        publish(RELEASE_A)
        manifest_a_repo = read_manifest(RELEASE_A)
        fw_a = manifest_a_repo["resources"]["framework"]["file"]
        biz_a = manifest_a_repo["resources"]["business"]["file"]
        check("A 版 framework 独立分包", fw_a.startswith("assets/framework-"), fw_a)
        check("A 版 business 独立资源", biz_a.startswith("assets/business-"), biz_a)

        # ---- 启动发布服务器 -------------------------------------------
        server_log_fh = open(SERVER_LOG, "wb")
        server_proc = subprocess.Popen(
            [sys.executable, str(SCRIPTS / "serve.py"), "--repo", str(REPO),
             "--host", "127.0.0.1", "--port", str(WEB_PORT), "--api-target", API_TARGET],
            stdout=server_log_fh, stderr=subprocess.STDOUT,
        )
        state = wait_http(f"{WEB_BASE}/__release/state", expect_json={"releaseId": RELEASE_A}, timeout=20)
        check("发布服务器当前版本=A", state["releaseId"] == RELEASE_A)
        wait_http(f"{WEB_BASE}/release-manifest.json")

        # ---- 浏览器（持久化配置 = 真实磁盘缓存） ------------------------
        from playwright.sync_api import sync_playwright

        pw = sync_playwright().start()
        browser = pw
        context = pw.chromium.launch_persistent_context(
            user_data_dir=str(PROFILE),
            executable_path=CHROMIUM,
            headless=True,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"],
            viewport={"width": 1440, "height": 900},
        )

        def attach_cdp(page):
            cdp = context.new_cdp_session(page)
            cdp.send("Network.enable")
            events: list[dict] = []

            def on_response(params):
                resp = params.get("response", {})
                events.append({
                    "url": resp.get("url", ""),
                    "status": resp.get("status"),
                    "from_disk_cache": bool(resp.get("fromDiskCache")),
                    "from_prefetch_cache": bool(resp.get("fromPrefetchCache")),
                })

            cdp.on("Network.responseReceived", on_response)
            return cdp, events

        page_a = context.new_page()
        cdp_a, events_a = attach_cdp(page_a)

        # ===== 会话 A：旧说明 + 打开发登记表并填好（暂不提交） ==========
        page_a.goto(f"{WEB_BASE}/source", wait_until="domcontentloaded", timeout=30000)
        page_a.wait_for_selector('[data-testid="module-desc"]', timeout=15000)
        desc_a = page_a.inner_text('[data-testid="module-desc"]')
        check("A 新会话显示原始信息源说明", OLD_DESC in desc_a, desc_a)
        marker_a = page_a.inner_text('[data-testid="release-version"]')
        check("A 页面发布标记=e2e-a", RELEASE_A in marker_a, marker_a.strip())
        rel_a_runtime = page_a.evaluate("() => window.__RELEASE__ && window.__RELEASE__.releaseId")
        check("A window.__RELEASE__.releaseId", rel_a_runtime == RELEASE_A, str(rel_a_runtime))

        page_a.click('[data-testid="open-create"]')
        page_a.wait_for_selector('[data-testid="create-modal"]', timeout=10000)
        page_a.fill('[data-testid="create-源名称"]', "E2E核验信息源A")
        page_a.fill('[data-testid="create-源类型"]', "Web")
        page_a.fill('[data-testid="create-URL"]', "https://example-a.test/source")
        check("A 登记表已打开且已填写", page_a.is_visible('[data-testid="submit-create"]'))

        # ===== 仅改一句说明，构建并发布 B ==============================
        original_source = patch_desc(NEW_DESC)
        try:
            build_release(RELEASE_B)
        finally:
            restore_desc(original_source)
            original_source = None
        manifest_b_repo = None
        publish(RELEASE_B)
        manifest_b_repo = read_manifest(RELEASE_B)
        fw_b = manifest_b_repo["resources"]["framework"]["file"]
        biz_b = manifest_b_repo["resources"]["business"]["file"]

        check("两版 framework 文件名完全一致（稳定依赖契约）", fw_a == fw_b, f"{fw_a} == {fw_b}")
        check("两版 business 文件名不同（业务文案契约）", biz_a != biz_b, f"{biz_a} -> {biz_b}")

        state_b = wait_http(f"{WEB_BASE}/__release/state", expect_json={"releaseId": RELEASE_B}, timeout=20)
        check("发布服务器已切换到 B", state_b["releaseId"] == RELEASE_B)

        # ===== 旧 A 页面不刷新，直接提交仍打开的登记表 ==================
        log_offset = SERVER_LOG.stat().st_size
        try:
            with page_a.expect_response(
                lambda r: r.request.method == "POST" and r.url.endswith("/api/source"), timeout=20000
            ) as resp_info:
                page_a.click('[data-testid="submit-create"]')
            post_resp = resp_info.value
            post_data = post_resp.json()
        except Exception as exc:  # noqa: BLE001
            check("A 旧会话提交登记表（POST /api/source）", False, str(exc))
            post_data = {}
        check("A 提交回执 ok 且文案正确", post_data.get("ok") is True and "信息源已登记" in str(post_data.get("message")),
              json.dumps(post_data, ensure_ascii=False)[:300])
        check("A 回执携带发起版本 e2e-a", (post_data.get("entry") or {}).get("release") == RELEASE_A,
              json.dumps((post_data.get("entry") or {}), ensure_ascii=False)[:300])
        page_a.wait_for_selector('[data-testid="receipt"]', timeout=10000)
        receipt_msg_a = page_a.inner_text('[data-testid="receipt-message"]')
        receipt_rel_a = page_a.inner_text('[data-testid="receipt-release"]')
        check("A 界面办理回执文案", "信息源已登记" in receipt_msg_a, receipt_msg_a)
        check("A 界面回执发起版本=e2e-a", receipt_rel_a.strip() == RELEASE_A, receipt_rel_a)

        # ===== 新会话（同缓存）访问 B ==================================
        page_b = context.new_page()
        cdp_b, events_b = attach_cdp(page_b)
        page_b.goto(f"{WEB_BASE}/source", wait_until="domcontentloaded", timeout=30000)
        page_b.wait_for_function(
            "() => (document.querySelector('[data-testid=module-desc]')?.textContent || '').includes(%r)" % NEW_DESC_MARKER,
            timeout=15000,
        )
        desc_b = page_b.inner_text('[data-testid="module-desc"]')
        check("B 新会话显示更正后的新说明", NEW_DESC_MARKER in desc_b and OLD_DESC not in desc_b.replace(NEW_DESC, ""),
              desc_b)
        marker_b = page_b.inner_text('[data-testid="release-version"]')
        check("B 页面发布标记=e2e-b", RELEASE_B in marker_b, marker_b.strip())
        rel_b_runtime = page_b.evaluate("() => window.__RELEASE__ && window.__RELEASE__.releaseId")
        check("B window.__RELEASE__.releaseId", rel_b_runtime == RELEASE_B, str(rel_b_runtime))

        # 等待网络事件落定
        page_b.wait_for_timeout(1200)
        fw_events = [e for e in events_b if e["url"].endswith("/" + fw_b)]
        fw_cache_hit = any(e["from_disk_cache"] or e["from_prefetch_cache"] for e in fw_events)
        fw_server_status = [e["status"] for e in fw_events]
        check("B 加载 framework 时命中浏览器缓存（不重新领取）",
              fw_cache_hit or any(e["status"] == 304 for e in fw_events),
              f"events={[(e['status'], e['from_disk_cache']) for e in fw_events]}")

        # 服务器访问日志：B 阶段不应出现 framework 的 200 传输；business-B 应被领取
        time.sleep(0.5)
        with open(SERVER_LOG, "rb") as fh:
            fh.seek(log_offset)
            log_b_phase = fh.read().decode("utf-8", "replace")
        fw_server_hits = [line for line in log_b_phase.splitlines() if fw_b in line and "GET" in line]
        biz_server_hits = [line for line in log_b_phase.splitlines() if biz_b in line and "GET" in line]
        check("B 阶段服务器未重传 framework 代码", not any("-> 200" in line for line in fw_server_hits),
              "; ".join(fw_server_hits) or "无 framework 请求")
        check("B 阶段领取了新 business 资源", any("-> 200" in line for line in biz_server_hits),
              "; ".join(biz_server_hits) or "未见 business 请求")

        # 新文案只存在于 business chunk（构建产物层面已验证，这里再验运行资源）
        biz_b_url = f"{WEB_BASE}/{biz_b}"
        status_biz_b, _, body_biz_b = http_status(biz_b_url)
        check("B business 资源可访问且含新说明", status_biz_b == 200 and NEW_DESC_MARKER.encode() in body_biz_b,
              f"status={status_biz_b}")

        # ===== B 会话也提交一条，核对第二版回执与发起版本 ==============
        page_b.click('[data-testid="open-create"]')
        page_b.wait_for_selector('[data-testid="create-modal"]', timeout=10000)
        page_b.fill('[data-testid="create-源名称"]', "E2E核验信息源B")
        page_b.fill('[data-testid="create-源类型"]', "API")
        page_b.fill('[data-testid="create-URL"]', "https://example-b.test/source")
        try:
            with page_b.expect_response(
                lambda r: r.request.method == "POST" and r.url.endswith("/api/source"), timeout=20000
            ) as resp_info:
                page_b.click('[data-testid="submit-create"]')
            post_b = resp_info.value.json()
        except Exception as exc:  # noqa: BLE001
            check("B 新会话提交登记表", False, str(exc))
            post_b = {}
        check("B 提交回执 ok", post_b.get("ok") is True, json.dumps(post_b, ensure_ascii=False)[:300])
        check("B 回执携带发起版本 e2e-b", (post_b.get("entry") or {}).get("release") == RELEASE_B,
              json.dumps((post_b.get("entry") or {}), ensure_ascii=False)[:300])
        page_b.wait_for_selector('[data-testid="receipt"]', timeout=10000)
        receipt_rel_b = page_b.inner_text('[data-testid="receipt-release"]')
        check("B 界面回执发起版本=e2e-b", receipt_rel_b.strip() == RELEASE_B, receipt_rel_b)

        # ===== 缓存契约响应头核对 ======================================
        st_fw, hdr_fw, _ = http_status(f"{WEB_BASE}/{fw_a}")
        cc_fw = hdr_fw.get("Cache-Control", "")
        check("framework 响应头 immutable 长缓存", st_fw == 200 and "immutable" in cc_fw and "max-age=31536000" in cc_fw, cc_fw)
        st_man, hdr_man, _ = http_status(f"{WEB_BASE}/release-manifest.json")
        check("清单响应头 no-cache", st_man == 200 and hdr_man.get("Cache-Control") == "no-cache", hdr_man.get("Cache-Control", ""))
        st_html, hdr_html, _ = http_status(f"{WEB_BASE}/source")
        check("SPA 路由回退 index.html 且 no-cache", st_html == 200 and hdr_html.get("Cache-Control") == "no-cache",
              hdr_html.get("Cache-Control", ""))

        # ===== 回滚窗口：CURRENT 回到 A ================================
        rollback(RELEASE_A)
        state_rb = wait_http(f"{WEB_BASE}/__release/state", expect_json={"releaseId": RELEASE_A}, timeout=20)
        check("回滚后只读清单与当前版本一致(A)", state_rb["releaseId"] == RELEASE_A)

        # 旧 B 页面引用的 business-B 哈希资源在当前 A 版本下已失效 -> 404
        st_old_biz, _, _ = http_status(f"{WEB_BASE}/{biz_b}")
        check("回滚后失效的 B business 资源返回 404", st_old_biz == 404, f"status={st_old_biz}")

        # 清单已回到 A，A business 资源恢复可用且内容是旧说明
        st_man_a, _, man_body = http_status(f"{WEB_BASE}/release-manifest.json")
        man_a_live = json.loads(man_body.decode("utf-8"))
        live_biz_a = man_a_live["resources"]["business"]["file"]
        check("回滚后清单指向 A business", live_biz_a == biz_a, f"{live_biz_a} == {biz_a}")
        st_biz_a, _, body_biz_a = http_status(f"{WEB_BASE}/{live_biz_a}")
        check("A business 资源恢复且含原始说明", st_biz_a == 200 and OLD_DESC.encode("utf-8") in body_biz_a
              and NEW_DESC_MARKER.encode() not in body_biz_a, f"status={st_biz_a}")

        # 浏览器内恢复核验（一）：仍打开的 B 旧页面强制刷新清单，
        # 按清单当前指向动态领取 A 的 business 资源（该 URL 未在 B 页面
        # 模块图中，是真实的“按资源清单恢复”动作）。
        recovered = page_b.evaluate(
            """async () => {
                const manifest = await window.__RELEASE_RUNTIME__.getManifest(true);
                const url = new URL(manifest.resources.business.file, location.origin).href;
                const mod = await import(url);
                const mods = mod.MODULES;
                const source = mods.find((m) => m.key === 'source');
                return { count: mods.length, releaseId: manifest.releaseId, sourceDesc: source && source.desc };
            }"""
        )
        check("旧 B 页面按刷新后的清单恢复业务资源（20 个模块）", recovered.get("count") == 20,
              json.dumps(recovered, ensure_ascii=False))
        check("清单恢复指向当前发布(A)且说明为原始文案",
              recovered.get("releaseId") == RELEASE_A and recovered.get("sourceDesc") == OLD_DESC,
              json.dumps(recovered, ensure_ascii=False))

        # 浏览器内恢复核验（二）：回滚后用同一持久缓存开新会话访问 /source，
        # 入口/框架命中缓存，清单与 business 回到 A，页面必须显示旧说明。
        page_c = context.new_page()
        cdp_c, events_c = attach_cdp(page_c)
        page_c.goto(f"{WEB_BASE}/source", wait_until="domcontentloaded", timeout=30000)
        page_c.wait_for_selector('[data-testid="module-desc"]', timeout=15000)
        desc_c = page_c.inner_text('[data-testid="module-desc"]')
        marker_c = page_c.inner_text('[data-testid="release-version"]')
        check("回滚后新会话显示 A 原始说明", OLD_DESC in desc_c and NEW_DESC_MARKER not in desc_c, desc_c)
        check("回滚后新会话发布标记=e2e-a", RELEASE_A in marker_c, marker_c.strip())
        page_c.wait_for_timeout(800)
        fw_cached_c = any(
            e["url"].endswith("/" + fw_a) and (e["from_disk_cache"] or e["from_prefetch_cache"])
            for e in events_c
        )
        check("回滚后新会话 framework 仍命中缓存", fw_cached_c,
              str([(e["status"], e["from_disk_cache"]) for e in events_c if fw_a in e["url"]]))

        # 回滚后 A 旧会话页面仍然存活且其 DOM/登记表状态可继续（页面未崩溃）
        check("A 旧会话页面回滚后仍存活", page_a.evaluate("() => !!document.querySelector('[data-module=source]')"))

        # 服务端日志中应能看到恢复期间对 A business 的领取
        time.sleep(0.3)
        with open(SERVER_LOG, "rb") as fh:
            log_all = fh.read().decode("utf-8", "replace")
        check("服务日志记录回滚后 A business 恢复请求",
              any(biz_a in line and "-> 200" in line for line in log_all.splitlines()),
              "见 serve.log")

    except Exception as exc:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        check("E2E 流程异常中断", False, repr(exc))
    finally:
        restore_desc(original_source)
        try:
            if context is not None:
                context.close()
        except Exception:  # noqa: BLE001
            pass
        if browser is not None:
            try:
                browser.stop()
            except Exception:  # noqa: BLE001
                pass
        for proc in (server_proc, backend_proc):
            if proc is not None:
                proc.terminate()
                try:
                    proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    proc.kill()
        for fh in (server_log_fh, backend_log_fh):
            try:
                fh.close()
            except Exception:  # noqa: BLE001
                pass
        print("\n================ E2E 核验汇总 ================", flush=True)
        passed = sum(1 for _, ok, _ in checks if ok)
        for name, ok, detail in checks:
            print(f"  [{'PASS' if ok else 'FAIL'}] {name}" + (f" -- {detail}" if (not ok and detail) else ""), flush=True)
        print(f"合计 {passed}/{len(checks)} 通过；临时目录 {ROOT}", flush=True)
        (ROOT / "result.json").write_text(
            json.dumps({"passed": passed, "total": len(checks),
                        "checks": [{"name": n, "ok": o, "detail": d} for n, o, d in checks]},
                       ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())

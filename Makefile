.PHONY: install backend frontend build release-build release-publish release-serve release-rollback release-verify

install:
	cd backend && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
	cd frontend && npm ci

backend:
	cd backend && ./run.sh

frontend:
	cd frontend && npm run dev

# ===== 发布缓存契约：稳定框架依赖与业务说明资源分包 =====
build:
	cd frontend && npm run build

# 用指定 RELEASE_ID 构建（不指定则按时间生成），产物含 release-manifest.json
release-build:
	cd frontend && npm run build

# 把 frontend/dist 发布到发布仓库并切换 CURRENT：make release-publish ID=rel-xxx
release-publish:
	python3 scripts/release/publish.py $(ID)

# 启动带缓存契约的发布服务器（默认 8080，/api 代理到 8000）
release-serve:
	python3 scripts/release/serve.py --port 8080 --api-target http://127.0.0.1:8000

# 回滚到指定版本：make release-rollback ID=rel-xxx
release-rollback:
	python3 scripts/release/rollback.py $(ID)

# 浏览器端到端核验：两次仅改说明的构建 + 缓存升级 + 旧会话提交 + 回滚恢复
release-verify:
	bash scripts/release/run-verify.sh

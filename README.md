# 网络舆情智能预警平台

采集多源舆情数据，用本地文本分类模型判断情感倾向与预警等级，低置信度转人工研判。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台（登记表/回执/发布标记）
│   ├── src/data/modules.ts              18个业务模块配置（构建为独立 business 资源）
│   ├── src/data/registry.ts             按发布清单加载的业务模块注册表
│   ├── src/release/release.ts           资源清单客户端、业务资源恢复与 chunk 恢复
│   ├── src/api/              统一请求封装
│   ├── vite.config.ts        稳定 framework 分包 + release-manifest 插件
│   └── public/desk/          独立的反馈研判静态工作台
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口（回执回显发起版本）
│   ├── app/frontend_static.py   可选：托管 frontend/dist 并设置缓存契约
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py         内存数据仓库与示例数据
├── scripts/release/          publish / rollback / serve / verify_e2e 发布与核验工具
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 信息源管理 | `source` | 信息源 | 源名称、源类型、URL |
| 采集任务 | `crawl` | 采集任务 | 任务名称、信息源、关键词 |
| 舆情收录 | `inbox` | 舆情条目 | 标题、来源、URL |
| 情感模型 | `model` | 模型版本 | 模型名称、算法类型、训练样本数 |
| 情感分析 | `predict` | 分析结果 | 舆情编号、预测情感、置信度 |
| 预警规则 | `rule` | 预警规则 | 规则名称、触发条件、预警等级 |
| 预警事件 | `alert` | 预警事件 | 事件编号、舆情编号、预警等级 |
| 专题追踪 | `topic` | 专题 | 专题名称、关键词组合、创建日期 |
| 人工研判 | `review` | 研判记录 | 舆情编号、研判人、研判意见 |
| 复核任务 | `task` | 复核单 | 任务编号、舆情编号、复核原因 |
| 标签字典 | `label` | 标签 | 标签名称、标签类别、判定说明 |
| 关键词库 | `keyword` | 关键词 | 关键词、词性、权重 |
| 舆情报告 | `report` | 舆情报告 | 报告名称、报告周期、统计范围 |
| 趋势分析 | `trend` | 趋势数据 | 分析日期、话题名称、热度值 |
| 标注反馈 | `feedback` | 标注记录 | 舆情编号、原始预测、人工标注 |
| 模型重训 | `retrain` | 训练记录 | 训练编号、训练样本、训练日期 |
| 敏感词管理 | `sensitive` | 敏感词 | 敏感词、级别、启用日期 |
| 竞品分析 | `compete` | 竞品档案 | 竞品名称、监测关键词、最新动态 |
| 信源核验 | `verify` | 核验记录 | 信息源编号、核验日期、核验方式 |
| 监控面板 | `dashboard` | 统计指标 | 统计日期、指标名称、指标值 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 发布与缓存契约：稳定依赖独立复用

业务说明（如“信息源管理”的一句说明）只存在于业务资源中，框架运行代码（Vue、vue-router）
拆成独立的内容哈希 chunk。**仅改模块说明文案再发布时，`framework-<hash>.js` 的文件名与
字节内容都不变**，带缓存的浏览器直接复用，不会重新传输同一套框架代码。

### 产物分包（`frontend/vite.config.ts`）

| 逻辑资源 | 产物 | 缓存契约 | 随说明文案变化？ |
| --- | --- | --- | --- |
| `framework` | `assets/framework-<hash>.js`（vue + vue-router） | `public, max-age=31536000, immutable` | 否（哈希不变） |
| `business` | `assets/business-<hash>.js`（`src/data/modules.ts` 独立入口，20 个模块说明/字段） | 同上，按新版本换哈希 | 是 |
| `entry` | `assets/index-<hash>.js`（引导、路由、API 封装、发布运行时，内含烘焙的 `RELEASE_ID`） | immutable | 随发布身份变化 |
| `WorkbenchView` | `assets/WorkbenchView-<hash>.js`（懒加载登记表界面） | immutable | 否（文案不在其中） |
| `styles` | `assets/index-<hash>.css` | immutable | 否 |
| `index.html` | 入口 | `no-cache`（每次 revalidate） | 引用随构建更新 |
| `release-manifest.json` / `manifest.json` | 资源清单 | `no-cache` | 每次发布更新 |

构建结束后 Vite 插件在 `dist/` 根目录写出 **`release-manifest.json`（资源清单）**：
记录 `releaseId`、`builtAt`、每个逻辑资源对应的实际哈希文件、sha256、字节数与缓存契约；
同时启用 Vite 标准清单 `dist/.vite/manifest.json`，并在根目录额外写一份 `manifest.json`
兼容按约定文件名读取清单的工具。

### 运行时恢复（`frontend/src/release/release.ts`、`src/data/registry.ts`）

- 构建时把 `RELEASE_ID`（环境变量 `RELEASE_ID`，缺省按时间生成）烘焙进首屏脚本，
  页面通过 `window.__RELEASE__.releaseId` 与页脚 `[data-testid="release-version"]`
  暴露“发起版本”；登记/动作请求体携带 `release`，后端把发起版本写入回执记录并回显。
- 进入 `/<moduleKey>` 前，路由守卫按清单加载 `business` 资源：生产环境
  `fetch('release-manifest.json', { cache: 'no-cache' })` → 动态 import 清单指向的
  `business-<hash>.js`；首次失败会强制刷新清单重试一次。
- 全局 chunk 加载失败处理会核对清单与当前发布并只重载一次（带循环保护），
  重载只领取与当前发布兼容的代码，未变的 framework 仍走缓存。
- 旧会话中已打开的登记表不依赖重新加载：旧页面 JS 仍在内存，提交走 `/api`，
  回执与发起版本始终属于旧发布；升级后的新会话则按新清单显示新说明。

### 发布、回滚与核验工具（`scripts/release/`）

```bash
# 1) 构建（可指定发布身份，会烘焙进页面与清单）
cd frontend && RELEASE_ID=rel-20261208-source-fix npm run build

# 2) 发布到发布仓库并原子切换 CURRENT（产物保存在 releases/<id>/，清单为该版本只读契约）
python3 scripts/release/publish.py rel-20261208-source-fix

# 3) 启动带缓存头的发布服务器（默认 8080；/api 代理到 127.0.0.1:8000；
#    每个请求实时读取 CURRENT，发布/回滚切换无需重启）
python3 scripts/release/serve.py --port 8080 --api-target http://127.0.0.1:8000

# 4) 回滚：把 CURRENT 指回仍保留的旧版本（不改动旧 release 目录与其清单）
python3 scripts/release/rollback.py rel-20261208-old

# 5) 一键浏览器端到端核验（两份仅差一句说明的生产构建 + 真实磁盘缓存升级 +
#    旧会话提交回执/发起版本 + framework 缓存命中 + 回滚后失效业务资源恢复）
bash scripts/release/run-verify.sh
# 等价于：/opt/fe29-browser/bin/python scripts/release/verify_e2e.py
```

`serve.py` 的契约：`index.html` 与清单 `no-cache`；`/assets/*-<hash>.*` 一年 immutable；
无扩展名的前端路由回退 `index.html`；**带扩展名但已不存在的资源（回滚后旧 business
哈希文件）返回 404**，由前端按清单恢复；`/__release/state` 返回当前 `releaseId` 与清单。

后端也可直接托管生产产物：`cd backend && ./run.sh` 后，若 `../frontend/dist` 存在，
FastAPI 会在所有 `/api` 路由之后挂载带同样缓存头的 SPA 静态服务（可用
`SERVE_FRONTEND=0` 关闭或 `FRONTEND_DIST` 指定目录）。

## 工作台使用

分类器在本机用带标签的反馈样本构建 TF-IDF 向量，按余弦相似度寻找邻近样本。样本不足或类别分数接近时转人工复核，复核记录会进入后续预测。无需模型密钥。

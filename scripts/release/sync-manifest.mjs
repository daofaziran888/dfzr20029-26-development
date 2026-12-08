#!/usr/bin/env node
/**
 * 构建后清单合并：把 Vite 标准清单（dist/.vite/manifest.json，Vite 5.4 位置）
 * 与本项目的发布契约清单（dist/release-manifest.json）合并写入根目录
 * dist/manifest.json，使两类清单读取方都能在约定文件名上拿到信息：
 *   - 按 Vite 结构读取的工具：manifest["index.html"].file 等；
 *   - 按发布契约读取的运行时/核验工具：manifest.resources.framework.file 等。
 * 运行时恢复始终使用纯契约文件 release-manifest.json。
 */
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const scriptsReleaseDir = dirname(fileURLToPath(import.meta.url))
const distDir = resolve(scriptsReleaseDir, '../../frontend/dist')
const richPath = resolve(distDir, 'release-manifest.json')
const vitePath = resolve(distDir, '.vite', 'manifest.json')
const outPath = resolve(distDir, 'manifest.json')

if (!existsSync(richPath)) {
  console.error(`[sync-manifest] 缺少 ${richPath}，请先执行 vite build`)
  process.exit(1)
}

const rich = JSON.parse(readFileSync(richPath, 'utf8'))
const viteManifest = existsSync(vitePath)
  ? JSON.parse(readFileSync(vitePath, 'utf8'))
  : {}

const merged = { ...viteManifest, ...rich, viteManifest }
writeFileSync(outPath, JSON.stringify(merged, null, 2), 'utf8')
console.log(
  `[sync-manifest] ${outPath} 已合并 Vite 清单（${Object.keys(viteManifest).length} 条）` +
    ` 与发布契约（releaseId=${rich.releaseId}）`,
)

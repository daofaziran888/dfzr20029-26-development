/**
 * 发布缓存契约运行时。
 *
 * 两类资源各自独立缓存：
 * - framework：vue / vue-router 等稳定依赖，文件名带内容哈希，
 *   仅业务说明文案变化时哈希不变，浏览器可长期 immutable 复用；
 * - business：20 个业务模块的说明/字段配置（src/data/modules.ts 构建出的
 *   business-<hash>.js），每次说明变更都会产生新哈希，并由
 *   release-manifest.json 把逻辑名 business 指向当前发布的文件。
 *
 * 旧页面遇到业务资源 404 / chunk 加载失败时，会以 no-cache 重新拉取
 * 资源清单，按清单领取与当前发布兼容的资源，而不是要求用户清空缓存。
 */
import type { ModuleMeta } from '@/data/types'

export const RELEASE_ID: string = __RELEASE_ID__
export const RELEASE_VERSION: string = __RELEASE_VERSION__
export const RELEASE_BUILT_AT: string = __RELEASE_BUILT_AT__

export const RELEASE_IDENTITY: ReleaseIdentity = {
  releaseId: RELEASE_ID,
  version: RELEASE_VERSION,
  builtAt: RELEASE_BUILT_AT,
}

const MANIFEST_URL = `${import.meta.env.BASE_URL}release-manifest.json`
const RELOAD_GUARD_KEY = 'sentiment-release-reload-attempted'

let manifestPromise: Promise<ReleaseManifest> | null = null

/** 安装发布身份到 window，便于页面标记、自动化核验与后端回执关联发起版本。 */
export function installReleaseIdentity(): void {
  window.__RELEASE__ = RELEASE_IDENTITY
  window.__RELEASE_RUNTIME__ = {
    getManifest: (force = false) => fetchReleaseManifest(force),
    loadBusinessModules,
  }
}

/** 读取资源清单；清单本身始终 revalidate，force 时绕过页面内缓存。 */
export function fetchReleaseManifest(force = false): Promise<ReleaseManifest> {
  if (!force && manifestPromise) return manifestPromise
  const promise = (async () => {
    const response = await fetch(MANIFEST_URL, {
      method: 'GET',
      cache: 'no-cache',
      headers: { Accept: 'application/json' },
    })
    if (!response.ok) {
      throw new Error(`资源清单读取失败（${response.status}）`)
    }
    const manifest = (await response.json()) as ReleaseManifest
    if (!manifest || manifest.schema !== 'sentiment-release-manifest/v1' || !manifest.resources) {
      throw new Error('资源清单格式不受支持')
    }
    return manifest
  })()
  if (!force) {
    manifestPromise = promise
    promise.catch(() => {
      manifestPromise = null
    })
  }
  return promise
}

function resolveAssetUrl(file: string): string {
  // 清单中的路径相对站点根（或 BASE_URL）；用 document.baseURI 兜底，
  // 保证在子路径部署与 file/特殊托管下也能解析。
  if (/^https?:\/\//.test(file)) return file
  const base = import.meta.env.BASE_URL || '/'
  return new URL(file.replace(/^\//, ''), new URL(base, document.baseURI)).href
}

async function importBusinessFile(file: string): Promise<ModuleMeta[]> {
  const url = resolveAssetUrl(file)
  // @vite-ignore：URL 来自发布清单，是当前发布实际产出的业务资源。
  const module = (await import(/* @vite-ignore */ url)) as {
    MODULES?: ModuleMeta[]
    default?: { MODULES?: ModuleMeta[] } | ModuleMeta[]
  }
  const modules =
    module.MODULES ??
    (Array.isArray(module.default) ? module.default : module.default?.MODULES)
  if (!Array.isArray(modules) || modules.length === 0) {
    throw new Error('清单指向的业务资源内容无效')
  }
  return modules
}

/**
 * 加载业务模块说明资源。
 *
 * 开发环境直接加载源码模块（Vite 即时编译）；生产环境按资源清单加载
 * 带内容哈希的 business chunk。首次加载失败时强制刷新清单并重试一次，
 * 覆盖“发布/回滚后旧业务资源哈希文件已失效”的恢复场景。
 */
export async function loadBusinessModules(): Promise<ModuleMeta[]> {
  if (import.meta.env.DEV) {
    const devUrl = '/src/data/modules.ts'
    const module = (await import(/* @vite-ignore */ devUrl)) as { MODULES: ModuleMeta[] }
    return module.MODULES
  }

  try {
    const manifest = await fetchReleaseManifest(false)
    const file = manifest.resources.business?.file
    if (!file) throw new Error('资源清单缺少 business 资源映射')
    return await importBusinessFile(file)
  } catch (firstError) {
    const manifest = await fetchReleaseManifest(true)
    const file = manifest.resources.business?.file
    if (!file) throw firstError instanceof Error ? firstError : new Error('业务资源恢复失败')
    return await importBusinessFile(file)
  }
}

function isChunkLoadError(error: unknown): boolean {
  if (!(error instanceof Error)) return false
  return (
    /Failed to fetch dynamically imported module|error loading dynamically imported module|Loading chunk [\d]+ failed|Importing a module script failed|ChunkLoadError|Loading CSS chunk/i.test(
      error.message,
    )
  )
}

function reloadOnceForCurrentRelease(): void {
  const attempted = sessionStorage.getItem(RELOAD_GUARD_KEY)
  if (attempted) {
    // 已经为同一会话尝试过清单恢复后的重载，避免死循环；把错误留给界面。
    return
  }
  sessionStorage.setItem(RELOAD_GUARD_KEY, RELEASE_ID)
  window.location.reload()
}

/**
 * 全局 chunk 加载失败恢复：动态路由/预加载的旧哈希资源在发布切换后 404 时，
 * 先核对资源清单与当前发布，再重载一次——重载只领取清单兼容的当前代码，
 * 未变化的 framework 仍走浏览器缓存。
 */
export function installChunkRecovery(): void {
  window.addEventListener('error', (event) => {
    const target = event.target as HTMLElement | null
    const tag = target?.tagName
    const assetUrl =
      tag === 'SCRIPT'
        ? target?.getAttribute('src')
        : tag === 'LINK'
          ? (target as HTMLLinkElement | null)?.href
          : undefined
    if (assetUrl && /\/assets\//.test(assetUrl)) {
      void recoverFromStaleAsset(assetUrl)
    }
  }, true)

  window.addEventListener('unhandledrejection', (event) => {
    if (isChunkLoadError(event.reason)) {
      void recoverFromStaleAsset(undefined, event.reason)
    }
  })
}

async function recoverFromStaleAsset(failedUrl?: string, error?: unknown): Promise<void> {
  try {
    const manifest = await fetchReleaseManifest(true)
    const currentEntry = manifest.resources.entry?.file
    const currentBusiness = manifest.resources.business?.file
    const failedMatchesCurrent =
      failedUrl &&
      (failedUrl.endsWith(currentEntry ?? '') || failedUrl.endsWith(currentBusiness ?? ''))
    // 失败的是旧发布资源（或无法定位），且清单已指向别的当前文件：
    // 重载以领取与当前发布兼容的代码。
    if (!failedMatchesCurrent) {
      reloadOnceForCurrentRelease()
    }
  } catch {
    // 清单也不可用时交给浏览器/界面的错误处理，不做静默循环。
    console.warn('[release] 资源恢复失败', error)
  }
}

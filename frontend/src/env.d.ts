/// <reference types="vite/client" />

interface ImportMetaEnv {
  readonly VITE_API_BASE?: string
  readonly VITE_APP_NAME?: string
}

interface ImportMeta {
  readonly env: ImportMetaEnv
}

// 由 vite.config.ts 的 define 在构建时注入的发布身份。
declare const __RELEASE_ID__: string
declare const __RELEASE_VERSION__: string
declare const __RELEASE_BUILT_AT__: string

interface Window {
  /** 本次页面实际运行的发布身份，旧会话与升级后会话各自携带自己的发起版本。 */
  __RELEASE__?: ReleaseIdentity
  /** 发布资源恢复入口（供运维核验与自动化恢复使用）。 */
  __RELEASE_RUNTIME__?: ReleaseRuntimeHooks
}

interface ReleaseIdentity {
  releaseId: string
  version: string
  builtAt: string
}

interface ReleaseManifestResource {
  file: string
  hash?: string
  sha256?: string
  bytes?: number
  cacheControl?: string
}

interface ReleaseManifest {
  schema: string
  releaseId: string
  version: string
  builtAt: string
  cacheContracts: Record<string, string>
  resources: Record<string, ReleaseManifestResource>
  assets?: Record<string, { type: string; bytes: number; sha256: string }>
  recovery?: { manifestUrl: string; strategy: string }
}

interface ReleaseRuntimeHooks {
  getManifest: (force?: boolean) => Promise<ReleaseManifest>
  loadBusinessModules: () => Promise<import('@/data/types').ModuleMeta[]>
}

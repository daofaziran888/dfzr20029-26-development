/**
 * 业务模块清单的运行时注册表。
 *
 * 数据来自发布资源（生产环境是 release-manifest.json 指向的
 * business-<hash>.js），路由守卫在进入模块页前确保加载完成；
 * 加载失败时工作台展示可重试的恢复面板，而不是白屏。
 */
import { ref } from 'vue'

import { loadBusinessModules } from '@/release/release'
import type { ModuleMeta } from './types'

export type RegistryStatus = 'idle' | 'loading' | 'ready' | 'error'

const modules = ref<ModuleMeta[]>([])
const status = ref<RegistryStatus>('idle')
const loadError = ref('')

let inflight: Promise<ModuleMeta[]> | null = null

export function ensureModuleRegistry(force = false): Promise<ModuleMeta[]> {
  if (status.value === 'ready' && !force) return Promise.resolve(modules.value)
  if (inflight && !force) return inflight

  status.value = 'loading'
  loadError.value = ''
  inflight = loadBusinessModules()
    .then((list) => {
      modules.value = list
      status.value = 'ready'
      return list
    })
    .catch((error: unknown) => {
      status.value = 'error'
      loadError.value = error instanceof Error ? error.message : '业务说明资源加载失败'
      throw error
    })
    .finally(() => {
      inflight = null
    })
  return inflight
}

export function getModuleMeta(key: string): ModuleMeta {
  const meta = modules.value.find((item) => item.key === key)
  if (!meta) throw new Error(`没有登记名为 ${key} 的业务模块`)
  return meta
}

export function useModuleRegistryState() {
  return {
    modules,
    status,
    loadError,
    ensure: ensureModuleRegistry,
  }
}

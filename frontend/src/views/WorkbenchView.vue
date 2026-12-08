<template>
  <section class="page" :data-module="moduleKey" :data-release-id="RELEASE_ID">
    <div v-if="registryStatus === 'loading'" class="module-state" data-testid="module-loading">
      <p>正在加载业务说明资源…</p>
    </div>

    <div
      v-else-if="registryStatus === 'error' || !meta"
      class="module-state module-error"
      data-testid="module-load-error"
    >
      <h2>业务说明资源暂不可用</h2>
      <p class="error-text">{{ loadError || '资源清单未返回当前发布的业务资源' }}</p>
      <button class="btn primary" data-testid="retry-module" type="button" @click="retryLoad">
        重新加载业务资源
      </button>
    </div>

    <template v-else-if="meta">
      <header class="page-head">
        <div>
          <h2>{{ meta.name }}</h2>
          <p class="page-desc" data-testid="module-desc">{{ meta.desc }}</p>
        </div>
        <div class="page-actions">
          <button class="btn primary" data-testid="open-create" type="button" @click="openCreate">
            登记{{ meta.entity }}
          </button>
          <button class="btn" data-testid="export" type="button" @click="exportRows">
            导出{{ meta.name }}清单
          </button>
        </div>
      </header>

      <div class="stat-row">
        <article v-for="item in stats" :key="item.label" class="stat-card">
          <span class="stat-label">{{ item.label }}</span>
          <strong class="stat-value">{{ item.value }}</strong>
        </article>
      </div>

      <p class="status-legend">
        <span v-for="item in statusSummary" :key="item.status" class="legend-item">
          {{ item.status }}：{{ item.count }}
        </span>
      </p>

      <form class="filter-bar" @submit.prevent="reload">
        <label v-for="field in filterFields" :key="field" class="filter-item">
          <span>{{ field }}</span>
          <input v-model="filters[field]" :data-testid="`filter-${field}`" :placeholder="`按${field}检索`" />
        </label>
        <button class="btn" data-testid="query" type="submit">查询</button>
        <button class="btn ghost" data-testid="reset" type="button" @click="resetFilters">重置条件</button>
      </form>

      <div class="table-scroll"><table class="data-table">
        <thead>
          <tr>
            <th v-for="column in meta.fields" :key="column">{{ column }}</th>
            <th>当前状态</th>
            <th>可执行动作</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="String(row.id)" :data-testid="`row-${row.id}`" :data-status="String(row.status)">
            <td v-for="column in meta.fields" :key="column">{{ row[column] ?? '—' }}</td>
            <td>{{ row.status }}</td>
            <td class="row-actions">
              <button
                v-for="action in meta.actions"
                :key="action"
                class="link"
                type="button"
                :data-testid="`action-${row.id}-${action}`"
                @click="runAction(action, row)"
              >
                {{ action }}
              </button>
            </td>
          </tr>
          <tr v-if="!rows.length">
            <td :colspan="meta.fields.length + 2" class="empty-state">
              暂无{{ meta.name }}数据，可先登记{{ meta.entity }}
            </td>
          </tr>
        </tbody>
      </table></div>

      <div v-if="showCreate" class="modal-backdrop" data-testid="create-modal">
        <form class="modal" @submit.prevent="submitCreate">
          <h3>登记{{ meta.entity }}</h3>
          <label v-for="field in meta.fields" :key="field" class="create-field">
            <span>{{ field }}</span>
            <input v-model="createValues[field]" :data-testid="`create-${field}`" :required="meta.fields.slice(0, 3).includes(field)" />
          </label>
          <div class="page-actions">
            <button class="btn" type="button" @click="showCreate = false">取消</button>
            <button class="btn primary" data-testid="submit-create" type="submit" :disabled="creating">
              {{ creating ? '提交中…' : '确认登记' }}
            </button>
          </div>
        </form>
      </div>

      <div
        v-if="receipt"
        class="receipt-banner"
        data-testid="receipt"
        :data-receipt-release="receipt.releaseId"
        role="status"
      >
        <span data-testid="receipt-message">{{ receipt.message }}</span>
        <span class="receipt-version">发起版本：<b data-testid="receipt-release">{{ receipt.releaseId }}</b></span>
        <button class="link" type="button" aria-label="关闭回执" @click="receipt = null">关闭</button>
      </div>

      <footer class="page-foot">
        <span>共 {{ total }} 条{{ meta.name }}记录</span>
        <span class="release-tag" data-testid="release-version" :data-release-id="RELEASE_ID">
          发布版本 {{ RELEASE_ID }}
        </span>
        <span v-if="errorMessage" class="error-text">{{ errorMessage }}</span>
      </footer>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import {
  createEntry,
  downloadEntries,
  listEntries,
  runAction as applyAction,
} from '@/api/backend-service'
import { useModuleRegistryState, ensureModuleRegistry } from '@/data/registry'
import { RELEASE_ID } from '@/release/release'
import type { EntryRow, ModuleMeta } from '@/data/types'

const props = defineProps<{ moduleKey: string }>()

const { modules, status: registryStatus, loadError } = useModuleRegistryState()
const meta = computed<ModuleMeta | null>(
  () => modules.value.find((item) => item.key === props.moduleKey) ?? null,
)

const rows = ref<EntryRow[]>([])
const total = ref(0)
const errorMessage = ref('')
const filters = ref<Record<string, string>>({})
const filterFields = computed(() => meta.value?.fields.slice(0, 3) ?? [])
const showCreate = ref(false)
const creating = ref(false)
const createValues = ref<Record<string, string>>({})
const receipt = ref<{ message: string; releaseId: string } | null>(null)
const stats = computed(() => {
  const current = meta.value
  if (!current) return []
  return [
    { label: current.metrics[0], value: total.value },
    { label: current.metrics[1], value: rows.value.filter((row) => row.status === current.statuses[1]).length },
    {
      label: current.metrics[2],
      value: rows.value.filter((row) => row.status === (current.statuses.includes('已确认') ? '已确认' : current.statuses[current.statuses.length - 1])).length,
    },
  ]
})
const statusSummary = computed(() => {
  const current = meta.value
  if (!current) return []
  return current.statuses.map((status) => ({
    status,
    count: rows.value.filter((row) => String(row.status) === status).length,
  }))
})

async function retryLoad() {
  try {
    await ensureModuleRegistry(true)
  } catch {
    // loadError 已由注册表状态驱动界面展示
  }
}

function resetFilters() {
  filters.value = {}
  void reload()
}

async function exportRows() {
  if (!meta.value) return
  errorMessage.value = ''
  try {
    await downloadEntries(meta.value.key, filters.value)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  }
}

function openCreate() {
  if (!meta.value) return
  createValues.value = Object.fromEntries(meta.value.fields.map((field) => [field, '']))
  errorMessage.value = ''
  receipt.value = null
  showCreate.value = true
}

async function submitCreate() {
  const current = meta.value
  if (!current) return
  creating.value = true
  errorMessage.value = ''
  try {
    const result = await createEntry(current.key, createValues.value, RELEASE_ID)
    if (!result.ok) throw new Error(result.message)
    showCreate.value = false
    // 办理回执同时记录本次会话的发起版本，供两版发布核对。
    receipt.value = { message: result.message, releaseId: RELEASE_ID }
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '登记失败'
  } finally {
    creating.value = false
  }
}

async function runAction(action: string, row: EntryRow) {
  const current = meta.value
  if (!current) return
  errorMessage.value = ''
  try {
    const result = await applyAction(current.key, Number(row.id), action, RELEASE_ID)
    if (!result.ok) throw new Error(result.message)
    receipt.value = { message: result.message, releaseId: RELEASE_ID }
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '操作失败'
  }
}

let requestNumber = 0
async function reload() {
  const currentMeta = meta.value
  if (!currentMeta) return
  const current = ++requestNumber
  errorMessage.value = ''
  try {
    const payload = await listEntries(currentMeta.key, filters.value)
    if (current !== requestNumber) return
    rows.value = payload.items
    total.value = payload.total
  } catch (error) {
    if (current === requestNumber) errorMessage.value = error instanceof Error ? error.message : '业务列表读取失败'
  }
}

onMounted(() => {
  if (meta.value) void reload()
})
</script>

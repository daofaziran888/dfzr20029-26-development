import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import { ensureModuleRegistry } from '@/data/registry'

// 工作台按路由懒加载：它是业务界面 chunk，与 framework 依赖分开缓存。
// 旧发布的工作台 chunk 在发布/回滚后失效时，由 release 运行时
// 核对资源清单并触发一次只领取当前兼容代码的重载。
const WorkbenchView = () => import('@/views/WorkbenchView.vue')

const router = createRouter({
  history: createWebHistory(import.meta.env.BASE_URL),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

// 进入业务模块页前，先按发布清单加载业务说明资源（带失败重试恢复）。
router.beforeEach(async (to) => {
  if (to.name === 'module') {
    try {
      await ensureModuleRegistry()
    } catch {
      // 错误状态由 WorkbenchView 的恢复面板展示并提供重试。
    }
  }
  return true
})

export default router

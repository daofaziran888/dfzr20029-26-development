import { fileURLToPath, URL } from 'node:url'
import { readFileSync } from 'node:fs'
import crypto from 'node:crypto'
import { defineConfig, type Plugin } from 'vite'
import vue from '@vitejs/plugin-vue'

// 后端地址默认取本文件里写的端口，起服务时可以用 VITE_PROXY_TARGET 覆盖，
// 这样换端口调试或做启动探针时前端不用改代码。
const proxyTarget = process.env.VITE_PROXY_TARGET ?? 'http://127.0.0.1:8000'

const packageJson = JSON.parse(
  readFileSync(fileURLToPath(new URL('./package.json', import.meta.url)), 'utf8'),
) as { version: string }

// 发布身份：同一套源码在“只改业务说明文案”的两次构建中，
// 框架 chunk 的内容哈希保持不变；RELEASE_ID 用来标识每次发布，
// 会被烘焙进首屏脚本，旧会话据此报告自己的“发起版本”。
const releaseId =
  process.env.RELEASE_ID ||
  `rel-${new Date().toISOString().replace(/[-:T.Z]/g, '').slice(0, 14)}-${crypto
    .createHash('sha1')
    .update(packageJson.version)
    .digest('hex')
    .slice(0, 6)}`
const releaseVersion = process.env.RELEASE_VERSION || packageJson.version
const releaseBuiltAt = new Date().toISOString()

export const releaseMeta = {
  schema: 'sentiment-release-manifest/v1',
  releaseId,
  version: releaseVersion,
  builtAt: releaseBuiltAt,
  toolchain: {
    node: process.version,
    vite: '5.4.21',
  },
}

function cacheControlForPath(pathname: string): string {
  const name = pathname.split('/').pop() ?? ''
  if (pathname.startsWith('/desk/')) return 'no-cache'
  if (name === 'index.html' || name === 'release-manifest.json' || name === 'manifest.json' || pathname.endsWith('.html')) {
    return 'no-cache'
  }
  if (pathname.startsWith('/assets/') && name.includes('-')) {
    return 'public, max-age=31536000, immutable'
  }
  return 'no-cache'
}

/**
 * 发布资源清单插件：构建结束后在 dist 根目录写出 release-manifest.json。
 * 清单把“逻辑资源”（framework / business / entry / styles）映射到本次发布
 * 带内容哈希的实际文件，并记录 sha256 与缓存契约。
 *
 * 旧页面在业务资源 404（发布/回滚后旧哈希文件已失效）时，
 * 重新拉取这份 no-cache 清单，即可领取与当前发布兼容的资源。
 *
 * 另外为 `vite preview` 注册与发布服务器一致的缓存头中间件，
 * 让直接用预览服务器核验时也遵守“哈希资源 immutable、清单/HTML no-cache”。
 */
function releaseManifestPlugin(): Plugin {
  return {
    name: 'sentiment-release-manifest',
    configurePreviewServer(server) {
      server.middlewares.use((req, res, next) => {
        const pathname = (req.url || '/').split('?')[0]
        res.setHeader('Cache-Control', cacheControlForPath(pathname))
        next()
      })
    },
    generateBundle(_options, bundle) {
      const assets: Record<
        string,
        { type: string; bytes: number; sha256: string }
      > = {}
      const resources: Record<
        string,
        { file: string; hash?: string; sha256: string; bytes: number; cacheControl: string }
      > = {}

      const cacheContracts = {
        html: 'no-cache',
        manifest: 'no-cache',
        framework: 'public, max-age=31536000, immutable',
        business: 'public, max-age=31536000, immutable',
        entry: 'public, max-age=31536000, immutable',
        styles: 'public, max-age=31536000, immutable',
        otherStatic: 'no-cache',
      }

      for (const [fileName, output] of Object.entries(bundle)) {
        if (fileName.endsWith('.map')) continue
        const source =
          output.type === 'asset' ? output.source : output.code
        const buffer =
          typeof source === 'string' ? Buffer.from(source, 'utf8') : Buffer.from(source)
        const sha256 = crypto.createHash('sha256').update(buffer).digest('hex')
        assets[fileName] = { type: output.type, bytes: buffer.length, sha256 }

        const hashMatch = fileName.match(/-([A-Za-z0-9_-]{8})\+?\.(?:js|css)$/)
        const hash = hashMatch?.[1]

        if (output.type === 'chunk') {
          if (output.name === 'framework') {
            resources.framework = {
              file: fileName,
              hash,
              sha256,
              bytes: buffer.length,
              cacheControl: cacheContracts.framework,
            }
          } else if (output.name === 'business') {
            resources.business = {
              file: fileName,
              hash,
              sha256,
              bytes: buffer.length,
              cacheControl: cacheContracts.business,
            }
          } else if (output.isEntry && fileName.endsWith('.js') && output.name !== 'business') {
            resources.entry = {
              file: fileName,
              hash,
              sha256,
              bytes: buffer.length,
              cacheControl: cacheContracts.entry,
            }
          }
        } else if (fileName.endsWith('.css')) {
          resources.styles = {
            file: fileName,
            hash,
            sha256,
            bytes: buffer.length,
            cacheControl: cacheContracts.styles,
          }
        } else if (fileName === 'index.html') {
          resources.html = {
            file: fileName,
            sha256,
            bytes: buffer.length,
            cacheControl: cacheContracts.html,
          }
        }
      }

      const manifest = {
        ...releaseMeta,
        // 清单自身与 index.html 始终重新校验；带哈希的资源永久不可变。
        cacheContracts,
        resources,
        assets,
        recovery: {
          manifestUrl: 'release-manifest.json',
          strategy:
            '旧页面捕获资源加载失败后，以 cache:no-cache 重新获取本清单，' +
            '按 resources.<logical>.file 加载当前发布的兼容资源。',
        },
      }

      const manifestText = JSON.stringify(manifest, null, 2)

      // 根目录 release-manifest.json 是运行时恢复使用的资源清单；
      // 同时写一份 manifest.json 兼容按约定文件名查找清单的部署/核验工具。
      this.emitFile({
        type: 'asset',
        fileName: 'release-manifest.json',
        source: manifestText,
      })
      this.emitFile({
        type: 'asset',
        fileName: 'manifest.json',
        source: manifestText,
      })
    },
  }
}

export default defineConfig({
  plugins: [vue(), releaseManifestPlugin()],
  define: {
    __RELEASE_ID__: JSON.stringify(releaseId),
    __RELEASE_VERSION__: JSON.stringify(releaseVersion),
    __RELEASE_BUILT_AT__: JSON.stringify(releaseBuiltAt),
  },
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    // 关掉自动打开页面：起服务时只打印地址，不拉起浏览器
    open: false,
    strictPort: false,
    proxy: {
      '/api': {
        target: proxyTarget,
        changeOrigin: true,
      },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    // 产出 Vite 标准清单（Vite 5.4 位于 dist/.vite/manifest.json）；
    // 根目录 release-manifest.json 为本项目的发布契约清单，
    // 构建后 sync-manifest.mjs 再合并出根 manifest.json 兼容两类读取方。
    manifest: true,
    rollupOptions: {
      // 业务说明资源是独立入口（运行时按清单 URL 动态 import），
      // 必须保留它的导出（MODULES）；Vite 默认 false 会把无人引用的
      // 入口导出 tree-shake 掉，导致资源加载后拿不到模块清单。
      preserveEntrySignatures: 'strict',
      // 业务说明资源（src/data/modules.ts）作为独立入口产出带哈希的
      // business chunk，与框架依赖走各自的缓存契约；应用运行时按
      // release-manifest.json 中的逻辑资源映射加载它。
      input: {
        index: fileURLToPath(new URL('./index.html', import.meta.url)),
        business: fileURLToPath(new URL('./src/data/modules.ts', import.meta.url)),
      },
      output: {
        // 稳定的分包命名：框架 chunk 名不随业务文案变化，
        // 仅改说明文案时其内容哈希保持一致，浏览器可独立复用缓存。
        manualChunks(id) {
          const normalized = id.replace(/\\/g, '/')
          if (normalized.includes('/node_modules/')) {
            if (
              normalized.includes('/vue/') ||
              normalized.includes('/@vue/') ||
              normalized.includes('/vue-router/')
            ) {
              return 'framework'
            }
          }
          return undefined
        },
        chunkFileNames: 'assets/[name]-[hash].js',
        entryFileNames: 'assets/[name]-[hash].js',
        assetFileNames: 'assets/[name]-[hash].[ext]',
      },
    },
  },
})

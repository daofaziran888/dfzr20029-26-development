import { createApp } from 'vue'

import App from './App.vue'
import router from './router'
import { installChunkRecovery, installReleaseIdentity } from './release/release'
import './styles/global.css'

installReleaseIdentity()
installChunkRecovery()

const app = createApp(App)
app.use(router)
app.mount('#app')

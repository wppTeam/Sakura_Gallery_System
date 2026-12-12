<template>
  <n-config-provider :theme-overrides="sakuraThemeOverrides">
    <n-message-provider>
      <n-dialog-provider>
        <n-notification-provider>
          <ErrorHandlerBridge />
          <router-view />
        </n-notification-provider>
      </n-dialog-provider>
    </n-message-provider>
  </n-config-provider>
</template>

<script setup lang="ts">
import { defineComponent, onMounted } from 'vue'
import { useMessage, type GlobalThemeOverrides } from 'naive-ui'
import { useAuthStore } from './stores/auth'
import { useAppStore } from './stores/app'
import { setGlobalErrorHandler } from './api'

const authStore = useAuthStore()
const appStore = useAppStore()

/**
 * 统一 Naive UI 与视觉百花樱花粉设计令牌，消除默认翡翠绿（#18a058）撞色。
 */
const sakuraThemeOverrides: GlobalThemeOverrides = {
  common: {
    primaryColor: '#c93a63',
    primaryColorHover: '#b12f55',
    primaryColorPressed: '#982548',
    primaryColorSuppl: '#e8628c',
    infoColor: '#5692c8',
    infoColorHover: '#457fb3',
    infoColorPressed: '#366a9a',
    successColor: '#3b9c80',
    successColorHover: '#2f856c',
    successColorPressed: '#256e59',
    warningColor: '#b5703c',
    warningColorHover: '#9c5d2f',
    warningColorPressed: '#844d24',
    errorColor: '#c93a63',
    errorColorHover: '#b12f55',
    errorColorPressed: '#982548',
    textColorBase: '#4a2b35',
    textColor1: '#4a2b35',
    textColor2: '#63474f',
    textColor3: '#8a6d76',
    borderColor: '#f3dde5',
    borderRadius: '12px',
    borderRadiusSmall: '8px',
    fontFamily: '"Noto Sans SC", -apple-system, BlinkMacSystemFont, "PingFang SC", sans-serif',
  },
  Button: {
    borderRadiusMedium: '999px',
    borderRadiusSmall: '999px',
    borderRadiusLarge: '999px',
  },
  Input: {
    borderHover: '1px solid #e8628c',
    borderFocus: '1px solid #c93a63',
    boxShadowFocus: '0 0 0 2px rgba(201, 58, 99, 0.16)',
  },
  Switch: {
    railColorActive: '#c93a63',
  },
  Tabs: {
    tabTextColorActiveLine: '#c93a63',
    tabTextColorHoverLine: '#c93a63',
    barColor: '#c93a63',
  },
}

/**
 * 把 axios 的全局错误接到 naive-ui 的 message 上。
 * 必须活在 n-message-provider 内部才能调用 useMessage，所以用无渲染子组件桥接。
 * （此前 setGlobalErrorHandler 从未被调用——接口错误只进控制台，用户看不到。）
 */
const ErrorHandlerBridge = defineComponent({
  name: 'ErrorHandlerBridge',
  setup() {
    const message = useMessage()
    onMounted(() => {
      setGlobalErrorHandler((text, type) => {
        message[type](text, { duration: 3600, closable: true })
      })
    })
    return () => null
  },
})

onMounted(() => {
  appStore.init()
  authStore.initFromStorage()
})
</script>

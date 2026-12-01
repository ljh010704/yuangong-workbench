import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// 开发代理：/api 转发到工作台后端（SSH 隧道），登录 Cookie/Header 同源透传
export default defineConfig({
  base: "/v2/", plugins: [react()],
  server: {
    proxy: {
      '/api': { target: 'http://127.0.0.1:18485', changeOrigin: true },
      '/selection': { target: 'http://127.0.0.1:18485', changeOrigin: true }
    }
  },
  build: { outDir: 'dist', sourcemap: false }
})

// Vite 的设定：前端开发服务器开在哪个端口
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],   // 让 Vite 看得懂 React 的 .tsx
  // 原本项目的前端用 5180，学习版用 5190，两个可以同时开
  // strictPort：5190 被占用就直接报错，不要自己跳到别的号码（不然后端的 CORS 对不上）
  server: { port: 5190, strictPort: true },
});

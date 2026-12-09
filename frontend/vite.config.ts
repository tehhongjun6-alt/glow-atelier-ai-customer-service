// Vite 的设定：前端开发服务器开在哪个端口
// Vite settings: which port the frontend dev server uses
import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  // 让 Vite 看得懂 React 的 .tsx
  // Let Vite understand React .tsx files
  plugins: [react()],
  // 前端固定用 5190（后端的 CORS 只允许这个端口）
  // The frontend always uses 5190 (the backend's CORS only allows this port)
  // strictPort：5190 被占用就直接报错，不要自己跳到别的号码（不然后端的 CORS 对不上）
  // strictPort: if 5190 is taken, fail instead of switching to another port (otherwise the backend's CORS would not match)
  server: { port: 5190, strictPort: true },
});

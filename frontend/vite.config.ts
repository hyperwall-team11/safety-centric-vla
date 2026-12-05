import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// Backend(FastAPI)에 CORS 설정이 없어 개발 서버가 /api 요청을 Backend로 넘긴다.
const backend = process.env.VITE_BACKEND_URL ?? "http://127.0.0.1:8000";
// 창고 CCTV: control의 `pixi run cctv-stream`(mujoco_bridge/cctv_stream.py)
const cctv = process.env.VITE_CCTV_URL ?? "http://127.0.0.1:8081";

const plantCctv = process.env.VITE_PLANT_CCTV_URL ?? "http://127.0.0.1:8082";

const amrPreview = process.env.VITE_AMR_PREVIEW_URL ?? "http://127.0.0.1:8083";
const warehouseDemo = process.env.VITE_WAREHOUSE_DEMO_URL ?? "http://127.0.0.1:5181";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "^/amr-detection[.]jpg": { target: amrPreview, changeOrigin: true, rewrite: () => "/preview.jpg" },
      "^/warehouse-fall-status$": { target: warehouseDemo, changeOrigin: true, rewrite: () => "/status" },
      "/api": { target: backend, changeOrigin: true, ws: true, rewrite: (path) => path.replace(/^\/api/, "") },
      "/plant-cctv": { target: plantCctv, changeOrigin: true, rewrite: (path) => path.replace(/^\/plant-cctv/, "") },
      "/cctv": { target: cctv, changeOrigin: true, rewrite: (path) => path.replace(/^\/cctv/, "") },
    },
  },
});

import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 開発時は `pbranch serve` (8765) へ API をプロキシする
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://127.0.0.1:8765" } },
});

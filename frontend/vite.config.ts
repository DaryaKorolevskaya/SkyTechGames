import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

// VITE_STATIC=true  — статическая сборка для GitHub Pages (данные из public/data/*.json).
// VITE_BASE=/Repo/  — путь сайта на GitHub Pages (https://<user>.github.io/<Repo>/).
// В dev-режиме запросы /api проксируются на бэкенд из docker compose (localhost:8000).
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, ".", "VITE_");
  return {
    base: env.VITE_BASE || "/",
    plugins: [react()],
    server: {
      port: 5173,
      proxy: {
        "/api": "http://localhost:8000",
      },
    },
  };
});

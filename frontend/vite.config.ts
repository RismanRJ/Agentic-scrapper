import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // The Go API runs on :8081 in dev; proxying keeps the frontend
    // same-origin so there's no CORS config to maintain.
    proxy: { "/api": { target: "http://localhost:8081", changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, "") } },
  },
});

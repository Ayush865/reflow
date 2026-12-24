import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = "http://localhost:8400";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 3400,
    proxy: { "/api": { target: api, changeOrigin: false }, "/health": { target: api, changeOrigin: false } },
  },
});

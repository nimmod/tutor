import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

const backendUrl = process.env.BACKEND_URL || "http://127.0.0.1:8000";

export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    proxy: {
      "/auth": backendUrl,
      "/subjects": backendUrl,
      "/session": backendUrl,
      "/profile": backendUrl,
      "/submit": backendUrl,
      "/events": backendUrl,
      "/admin": backendUrl
    }
  }
});

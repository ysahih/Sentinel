import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = process.env.SENTINEL_API ?? "http://localhost:8000";
const proxied = ["/packs", "/agent", "/alerts", "/jobs", "/health"];

export default defineConfig({
  base: "/ui/",
  plugins: [react()],
  server: {
    proxy: Object.fromEntries(proxied.map((path) => [path, api])),
  },
});

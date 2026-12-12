import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const api = process.env.SENTINEL_API ?? "http://localhost:8000";
const proxied = ["/auth", "/packs", "/agent", "/alerts", "/jobs", "/health"];

export default defineConfig({
  base: "/ui/",
  plugins: [react()],
  build: {
    // fonts stay separate files: the API's Content Security Policy refuses data: fonts
    assetsInlineLimit: (file) => (/\.(woff2?|ttf)$/.test(file) ? false : undefined),
  },
  server: {
    proxy: Object.fromEntries(proxied.map((path) => [path, api])),
  },
});

import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development the page is served on :5173 and the API on :8000. The proxy makes the browser
// think they are one site, so the login cookie and the "request must come from the dashboard"
// check just work. FRONTEND_ORIGIN in .env must be http://localhost:5173 (the default).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    proxy: { "/api": "http://localhost:8000" },
  },
  test: {
    // The default "forks" pool timed out while starting its workers on Windows; threads work.
    pool: "threads",
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test/setup.ts",
    css: false,
    // The machine can be busy (many test files start at once): give each test room.
    testTimeout: 20000,
  },
});

import { loadEnv } from "vite";
import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// In development the page is served on :5173 and the API on :8000. The proxy makes the browser
// think they are one site, so the login cookie and the "request must come from the dashboard"
// check just work. FRONTEND_ORIGIN in .env must be http://localhost:5173 (the default).
export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5173,
    // API_URL lets you point the page at another API (for example a test one) without editing this file.
    proxy: { "/api": loadEnv(mode, ".", "API_URL").API_URL ?? "http://localhost:8000" },
  },
  test: {
    // The default "forks" pool timed out while starting its workers on Windows; threads work.
    pool: "threads",
    environment: "jsdom",
    globals: true,
    setupFiles: "./src/test/setup.ts",
    css: false,
    coverage: {
      provider: "v8",
      include: ["src/**/*.{ts,tsx}"],
      exclude: ["src/**/*.test.{ts,tsx}", "src/test/**", "src/main.tsx", "src/**/*.d.ts"],
      reporter: ["text-summary", "text"],
      // Measured 2026-12-26: 97% statements, 94% branches. CI fails below these.
      thresholds: { statements: 90, branches: 85, functions: 90, lines: 90 },
    },
    // The machine can be busy (many test files start at once): give each test room.
    testTimeout: 20000,
  },
}));

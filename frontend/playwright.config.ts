import { defineConfig } from "@playwright/test";

// Frontend canonical port is 3000 (matches backend CORS), but :3000 can be occupied
// locally; the smoke owns an isolated port so it never collides with a dev server or Docker.
const PORT = 3137;

export default defineConfig({
  testDir: "./tests/e2e",
  use: { baseURL: `http://localhost:${PORT}` },
  webServer: {
    command: `npx next dev -p ${PORT}`,
    // IPv4 host: Docker squats the IPv6 :8000 on this machine; 127.0.0.1 reaches uvicorn.
    // (Committed .env.local keeps localhost:8000 for clean machines.)
    env: { NEXT_PUBLIC_API_BASE: "http://127.0.0.1:8000" },
    url: `http://localhost:${PORT}`,
    reuseExistingServer: false,
    timeout: 120_000,
  },
});

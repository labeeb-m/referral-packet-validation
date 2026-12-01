import { randomUUID } from "node:crypto";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { defineConfig } from "@playwright/test";

const backend = "http://127.0.0.1:8015";
const frontend = "http://127.0.0.1:3015";
const python = process.env.REFERRAL_TEST_PYTHON ?? (process.platform === "win32"
  ? "backend/.venv/Scripts/python.exe" : "backend/.venv/bin/python");

export default defineConfig({
  testDir: "./tests/e2e",
  workers: 1,
  timeout: 45_000,
  use: { baseURL: frontend, viewport: { width: 1440, height: 1000 }, trace: "retain-on-failure" },
  webServer: [
    {
      command: '"' + python + '" -B -m uvicorn referral_verifier.api:app --app-dir backend --host 127.0.0.1 --port 8015',
      url: backend + "/api/v1/review/cases",
      env: { REFERRAL_REVIEW_DB: join(tmpdir(), "referral-e2e-" + randomUUID() + ".sqlite3"),
        REFERRAL_PUBLIC_DEMO: "1", OPENAI_API_KEY: "", GEMINI_API_KEY: "", REFERRAL_LLM_API_KEY: "" },
      timeout: 60_000,
    },
    {
      command: "npm run dev -- --hostname 127.0.0.1 --port 3015",
      url: frontend,
      env: { REFERRAL_API_URL: backend },
      timeout: 90_000,
    },
  ],
});

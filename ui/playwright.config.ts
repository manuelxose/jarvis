import { defineConfig, devices } from '@playwright/test'

/**
 * Visual QA infrastructure (Phase 1 scope: prove the pipeline works, not
 * cover final visual design). Desktop-only viewports per section 16 —
 * mobile is not a Jarvis target.
 */
export default defineConfig({
  testDir: './src/testing',
  // Desktop bridge lifecycle tests require the owned dev server in the scoped config.
  testIgnore: 'desktop-command-center.spec.ts',
  fullyParallel: true,
  // ponytail: capped — screenshot capture under >4 concurrent workers on this
  // WSL host showed occasional single-pixel paint-timing flakes (observed on
  // 'speaking' state, passed on isolated re-run). Ceiling: if flakes persist
  // at 4, move to serial for the *-screenshot tests specifically.
  // On Windows the workers share one GPU: at 4, full-page captures at 2560x1440 do not settle within 5 s.
  workers: process.platform === 'win32' ? 2 : 4,
  reporter: 'list',
  use: {
    baseURL: 'http://localhost:4173',
    // Deterministic screenshots and a standing check that the reduced-motion
    // path (section 13/14) never breaks layout or interaction.
    reducedMotion: 'reduce',
    // Windows' headless shell rasterises in software: the Command Center at full motion paints 28 frames
    // in 10 s there against 2341 with the GPU. The full Chromium build uses the GPU, as the Electron shell does.
    ...(process.platform === 'win32' ? { channel: 'chromium' } : {}),
  },
  webServer: {
    command: 'npm run preview -- --port 4173',
    url: 'http://localhost:4173',
    reuseExistingServer: !process.env.CI,
    timeout: 30_000,
  },
  projects: [
    {
      name: 'desktop-1080p',
      use: { ...devices['Desktop Chrome'], viewport: { width: 1920, height: 1080 } },
    },
    {
      name: 'desktop-1440p',
      use: { ...devices['Desktop Chrome'], viewport: { width: 2560, height: 1440 } },
    },
  ],
})

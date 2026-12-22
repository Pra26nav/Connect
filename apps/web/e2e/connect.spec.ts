import { expect, test } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";

test.describe("Connect E2E & Accessibility", () => {
  test("login, axe-core audit, optimistic send, thread reply, and workspace switching", async ({
    page,
  }) => {
    await page.goto("/");

    // 1. Auth screen accessibility audit (exclude minor color contrast variations only if system dark/light differs, otherwise enforce critical WCAG rules)
    await expect(page.getByRole("heading", { name: /Sign in to Connect/i })).toBeVisible();
    const authAxe = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa"])
      .analyze();
    expect(authAxe.violations).toEqual([]);

    // 2. Demo Login as Alice in acme
    await page.getByRole("button", { name: /Demo Login \(Alice · acme\)/i }).click();
    await expect(page.getByText("Acme Corp")).toBeVisible();
    await expect(page.getByText("Live")).toBeVisible();
    await expect(
      page.getByText("Welcome to the Acme Corp workspace on Connect!")
    ).toBeVisible();

    // 3. Main shell axe-core accessibility audit
    const appAxe = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa"])
      .analyze();
    expect(appAxe.violations).toEqual([]);

    // 4. Optimistic message send (wait for confirmation before thread action)
    const uniqueMsg = `Playwright E2E message ${Date.now()}`;
    const composer = page.locator("textarea.composer-textarea");
    await composer.fill(uniqueMsg);
    await page.getByRole("button", { name: /^Send$/ }).click();

    const sentArticle = page.locator("article.message-row", { hasText: uniqueMsg });
    await expect(sentArticle).toBeVisible();
    await expect(sentArticle.locator(".status-sending")).toHaveCount(0);
    await expect(sentArticle.locator(".status-failed")).toHaveCount(0);

    // 5. Thread reply
    await sentArticle.hover();
    await sentArticle.getByRole("button", { name: "Reply in thread" }).click();

    const threadPane = page.getByRole("complementary", { name: "Thread replies" });
    await expect(threadPane).toBeVisible();

    const uniqueReply = `Thread reply ${Date.now()}`;
    await threadPane.getByLabel("Reply in thread").fill(uniqueReply);
    await threadPane.getByRole("button", { name: /^Reply$/ }).click();

    await expect(threadPane.getByText(uniqueReply)).toBeVisible();
    await expect(threadPane.locator(".status-sending")).toHaveCount(0);
    await expect(threadPane.getByText("1 reply")).toBeVisible();

    // 6. Multi-workspace switching (acme -> globex)
    await page.getByRole("button", { name: "Switch to Globex Corporation" }).click();
    await expect(page.getByRole("heading", { name: /Sign in to Connect/i })).toBeVisible();

    await page.getByRole("button", { name: /Bob \(Owner · globex\)/i }).click();
    await expect(page.getByText("Globex Corporation")).toBeVisible();
    await expect(page.getByText("Welcome to Globex Corporation!")).toBeVisible();
    // Ensure acme's private channel does not leak into globex sidebar
    await expect(page.getByRole("button", { name: /leadership/i })).toHaveCount(0);
  });

  test("two tabs in same workspace exchange live WS messages while another workspace sees zero cross-tenant data", async ({
    browser,
  }) => {
    const ctxAlice = await browser.newContext();
    const ctxBob = await browser.newContext();
    const ctxGlobex = await browser.newContext();

    const tabAlice = await ctxAlice.newPage();
    const tabBob = await ctxBob.newPage();
    const tabGlobex = await ctxGlobex.newPage();

    try {
      // Tab 1: Alice in acme (#general)
      await tabAlice.goto("/");
      await tabAlice.getByRole("button", { name: /Demo Login \(Alice · acme\)/i }).click();
      await expect(
        tabAlice.getByText("Welcome to the Acme Corp workspace on Connect!")
      ).toBeVisible();

      // Tab 2: Bob in acme (#general)
      await tabBob.goto("/");
      await tabBob.getByRole("button", { name: /Bob \(Admin · acme\)/i }).click();
      await expect(
        tabBob.getByText("Welcome to the Acme Corp workspace on Connect!")
      ).toBeVisible();
      await expect(tabBob.getByText("Live")).toBeVisible();

      // Tab 3: Bob in globex (#general)
      await tabGlobex.goto("/");
      await tabGlobex.getByRole("button", { name: /Bob \(Owner · globex\)/i }).click();
      await expect(tabGlobex.getByText("Welcome to Globex Corporation!")).toBeVisible();

      // Alice sends a message -> Bob's tab in acme receives it live without reload
      const liveText = `Live cross-tab smoke ${Date.now()}`;
      await tabAlice.locator("textarea.composer-textarea").fill(liveText);
      await tabAlice.getByRole("button", { name: /^Send$/ }).click();

      await expect(tabBob.locator("article.message-row", { hasText: liveText })).toBeVisible({
        timeout: 10000,
      });

      // Globex tab must see zero acme messages or private channels
      await expect(tabGlobex.getByText(liveText)).toHaveCount(0);
      await expect(tabGlobex.getByRole("button", { name: /leadership/i })).toHaveCount(0);
    } finally {
      await ctxAlice.close();
      await ctxBob.close();
      await ctxGlobex.close();
    }
  });

  test("audio huddle bar joins, toggles mute/unmute, syncs participant tiles across tabs, and passes axe-core", async ({
    browser,
  }) => {
    const ctxAlice = await browser.newContext({ permissions: ["microphone"] });
    const ctxBob = await browser.newContext({ permissions: ["microphone"] });
    const ctxGlobex = await browser.newContext({ permissions: ["microphone"] });

    const tabAlice = await ctxAlice.newPage();
    const tabBob = await ctxBob.newPage();
    const tabGlobex = await ctxGlobex.newPage();

    try {
      await tabAlice.goto("/");
      await tabAlice.getByRole("button", { name: /Demo Login \(Alice · acme\)/i }).click();
      await expect(tabAlice.getByText("Live", { exact: true })).toBeVisible();

      await tabBob.goto("/");
      await tabBob.getByRole("button", { name: /Bob \(Admin · acme\)/i }).click();
      await expect(tabBob.getByText("Live", { exact: true })).toBeVisible();

      await tabGlobex.goto("/");
      await tabGlobex.getByRole("button", { name: /Bob \(Owner · globex\)/i }).click();
      await expect(tabGlobex.getByText("Live")).toBeVisible();

      // Alice starts a huddle in #general
      await tabAlice.getByRole("button", { name: /Start audio huddle in #general/i }).click();
      const aliceHuddle = tabAlice.getByRole("region", { name: /Audio huddle in #general/i });
      await expect(aliceHuddle).toBeVisible();
      await expect(aliceHuddle.getByLabel("1 of 4 participants")).toBeVisible();
      await expect(aliceHuddle.getByText(/Alice Mercer \(You\)/i)).toBeVisible();

      // Run axe-core WCAG 2.0 A/AA scan with active HuddleBar open
      const huddleAxe = await new AxeBuilder({ page: tabAlice })
        .withTags(["wcag2a", "wcag2aa"])
        .analyze();
      expect(huddleAxe.violations).toEqual([]);

      // Bob sees the active huddle banner in #general and joins -> 2/4 participants
      const bobBanner = tabBob.getByRole("region", { name: /Active audio huddle in #general/i });
      await expect(bobBanner).toBeVisible({ timeout: 10000 });
      await bobBanner.getByRole("button", { name: /Join audio huddle in #general/i }).click();

      const bobHuddle = tabBob.getByRole("region", { name: /Audio huddle in #general/i });
      await expect(bobHuddle.getByLabel("2 of 4 participants")).toBeVisible({ timeout: 10000 });
      await expect(aliceHuddle.getByLabel("2 of 4 participants")).toBeVisible({ timeout: 10000 });

      // Mute/unmute toggles ARIA pressed state and syncs Muted badge across tabs
      const muteBtn = aliceHuddle.getByRole("button", { name: "Mute microphone" });
      await expect(muteBtn).toHaveAttribute("aria-pressed", "false");
      await muteBtn.click();
      const unmuteBtn = aliceHuddle.getByRole("button", { name: "Unmute microphone" });
      await expect(unmuteBtn).toHaveAttribute("aria-pressed", "true");
      await expect(bobHuddle.getByLabel(/Alice Mercer, Muted/i)).toBeVisible({ timeout: 10000 });
      await unmuteBtn.click();
      await expect(aliceHuddle.getByRole("button", { name: "Mute microphone" })).toHaveAttribute(
        "aria-pressed",
        "false"
      );

      // Globex must never see acme's huddle
      await expect(
        tabGlobex.getByRole("region", { name: /Audio huddle in #general/i })
      ).toHaveCount(0);

      // Alice leaves -> Bob drops back to 1/4
      await aliceHuddle.getByRole("button", { name: /Leave audio huddle/i }).click();
      await expect(aliceHuddle.getByRole("button", { name: /Leave audio huddle/i })).toHaveCount(0);
      await expect(bobHuddle.getByLabel("1 of 4 participants")).toBeVisible({ timeout: 10000 });
    } finally {
      await ctxAlice.close();
      await ctxBob.close();
      await ctxGlobex.close();
    }
  });

  test("channel canvas drawer supports markdown/checklist blocks, per-block locks, live sync, and conflict banner", async ({
    browser,
  }) => {
    const ctxAlice = await browser.newContext();
    const ctxBob = await browser.newContext();
    const tabAlice = await ctxAlice.newPage();
    const tabBob = await ctxBob.newPage();

    try {
      await tabAlice.goto("/");
      await tabAlice.getByRole("button", { name: /Demo Login \(Alice · acme\)/i }).click();
      await expect(tabAlice.getByText("Live", { exact: true })).toBeVisible();

      await tabBob.goto("/");
      await tabBob.getByRole("button", { name: /Bob \(Admin · acme\)/i }).click();
      await expect(tabBob.getByText("Live", { exact: true })).toBeVisible();

      // Both users open the toggleable Canvas drawer in #general
      await tabAlice.getByRole("button", { name: /Channel canvas/i }).click();
      await tabBob.getByRole("button", { name: /Channel canvas/i }).click();

      const aliceCanvas = tabAlice.getByRole("complementary", { name: /Channel canvas for #general/i });
      const bobCanvas = tabBob.getByRole("complementary", { name: /Channel canvas for #general/i });
      await expect(aliceCanvas).toBeVisible();
      await expect(bobCanvas).toBeVisible();

      // Accessibility scan with Canvas drawer open
      const canvasAxe = await new AxeBuilder({ page: tabAlice })
        .withTags(["wcag2a", "wcag2aa"])
        .analyze();
      expect(canvasAxe.violations).toEqual([]);

      // Alice locks and starts editing the Markdown block -> Bob sees lock badge & disabled Edit button
      await aliceCanvas.getByRole("button", { name: "Edit markdown block" }).click();
      await expect(aliceCanvas.getByText("🔒 Editing (You)")).toBeVisible();
      await expect(bobCanvas.getByText(/🔒 Locked by Alice Mercer/i)).toBeVisible({
        timeout: 10000,
      });
      await expect(bobCanvas.getByRole("button", { name: "Edit markdown block" })).toBeDisabled();

      // Alice saves Markdown update -> Bob sees the new text live via WS Pub/Sub & lock releases
      const updatedNote = `Sprint canvas sync ${Date.now()}`;
      await aliceCanvas.getByLabel("Markdown block content").fill(updatedNote);
      await aliceCanvas.getByRole("button", { name: "Save block" }).click();

      await expect(bobCanvas.getByText(updatedNote)).toBeVisible({ timeout: 10000 });
      await expect(bobCanvas.getByRole("button", { name: "Edit markdown block" })).toBeEnabled();

      // Conflict handling: Bob opens Edit on markdown block (captures base version),
      // Alice adds a new checklist block (advances server version), Bob sees conflict banner
      await bobCanvas.getByRole("button", { name: "Edit markdown block" }).click();
      await aliceCanvas.getByRole("button", { name: "+ Checklist block" }).click();

      const conflictBanner = bobCanvas.getByRole("alert");
      await expect(conflictBanner).toBeVisible({ timeout: 10000 });
      await expect(conflictBanner.getByText(/Version conflict/i)).toBeVisible();

      await conflictBanner.getByRole("button", { name: "Load latest" }).click();
      await expect(conflictBanner).toHaveCount(0);
    } finally {
      await ctxAlice.close();
      await ctxBob.close();
    }
  });

  test("Tier 3 slash commands, SVG admin analytics, runtime theming, webhooks/API keys, and offline IndexedDB outbox replay", async ({
    browser,
  }) => {
    const context = await browser.newContext();
    const page = await context.newPage();

    try {
      await page.goto("/");
      await page.getByRole("button", { name: /Demo Login \(Alice · acme\)/i }).click();
      await expect(page.getByText("Live", { exact: true })).toBeVisible();

      // 1. Slash command /poll + interactive vote
      const composer = page.locator("textarea.composer-textarea");
      await composer.fill("/poll Preferred runtime? | FastAPI | Vite");
      await page.getByRole("button", { name: /^Send$/ }).click();
      const pollArticle = page.locator("article.message-row", {
        hasText: "Preferred runtime?",
      });
      await expect(pollArticle).toBeVisible({ timeout: 10000 });
      await pollArticle.getByRole("button", { name: /FastAPI/i }).click();
      await expect(pollArticle.getByText(/1 total vote/i)).toBeVisible({ timeout: 10000 });

      // 2. Offline IndexedDB outbox queue & idempotent replay on reconnect
      await context.setOffline(true);
      await expect(page.getByText(/Offline mode/i)).toBeVisible();

      const offlineMsg = `Offline queued E2E ${Date.now()}`;
      await composer.fill(offlineMsg);
      await page.getByRole("button", { name: /^Send$/ }).click();

      const queuedRow = page.locator("article.message-row", { hasText: offlineMsg });
      await expect(queuedRow).toBeVisible();
      await expect(queuedRow.locator(".status-queued")).toBeVisible();

      await context.setOffline(false);
      await expect(queuedRow.locator(".status-queued")).toHaveCount(0, { timeout: 10000 });
      await expect(queuedRow.locator(".status-failed")).toHaveCount(0);

      // 3. Admin modal: SVG Analytics, Runtime Theme injection, and isolated Bots & Webhooks tab
      await page.getByRole("button", { name: /Admin/i }).click();
      const modal = page.getByRole("dialog");
      await expect(modal).toBeVisible();
      await expect(
        modal.getByRole("img", { name: "Daily active users and message volume chart" })
      ).toBeVisible();
      await expect(
        modal.getByRole("img", { name: "Hourly message volume heatmap" })
      ).toBeVisible();

      const adminAxe = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa"])
        .analyze();
      expect(adminAxe.violations).toEqual([]);

      // Switch to Workspace Theme tab and verify runtime CSS variable injection
      await modal.getByRole("tab", { name: /Workspace Theme/i }).click();
      const accentInput = modal.getByPlaceholder("#1264a3");
      await accentInput.fill("#0f766e");
      await modal.getByRole("button", { name: "Save Theme" }).click();
      await expect(modal.getByText(/Workspace theme saved/i)).toBeVisible({ timeout: 10000 });
      const appliedAccent = await page.evaluate(() =>
        getComputedStyle(document.documentElement).getPropertyValue("--color-brand-accent").trim()
      );
      expect(appliedAccent.toLowerCase()).toBe("#0f766e");

      // Reset default theme cleanly
      await modal.getByRole("button", { name: "Reset Default" }).click();
      await expect(modal.getByText(/Reset to default Connect theme/i)).toBeVisible();

      // Switch to Bots & Webhooks tab (Theme form must NOT render here)
      await modal.getByRole("tab", { name: /Bots & Webhooks/i }).click();
      await expect(modal.getByPlaceholder("#1264a3")).toHaveCount(0);
      await modal.getByPlaceholder("Webhook name (e.g. GitHub CI)").fill("Release Hook");
      await modal.getByRole("button", { name: "Create Webhook" }).click();
      await expect(modal.getByText(/Secret for "Release Hook"/i)).toBeVisible({
        timeout: 10000,
      });

      await modal.getByPlaceholder("Bot / API key name").fill("CI Key");
      await modal.getByRole("button", { name: "Create Key" }).click();
      await expect(modal.getByText(/Copy API Key now/i)).toBeVisible({ timeout: 10000 });
    } finally {
      await context.close();
    }
  });
});

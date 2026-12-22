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
      await expect(tabAlice.getByText("Live")).toBeVisible();

      await tabBob.goto("/");
      await tabBob.getByRole("button", { name: /Bob \(Admin · acme\)/i }).click();
      await expect(tabBob.getByText("Live")).toBeVisible();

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
});

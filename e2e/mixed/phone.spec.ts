import { expect, type Page, test } from "@playwright/test";
import { clean } from "./clean";

// The panel on a phone, 390 px wide, in light and dark: screenshots of the parts that broke in rc.3,
// each with a check of the layout itself, so a failure says what's wrong before you open the diff.
// Baselines are from CI (Linux, Playwright's Chromium); the Grid/List switch is in Pro's fleet e2e,
// since three robots show no switch.
const PASSWORD = process.env.STYRI_ADMIN_PASSWORD ?? "styri-demo";

test.beforeEach(clean);
test.setTimeout(90_000);
test.use({ viewport: { width: 390, height: 844 }, deviceScaleFactor: 2, isMobile: true, hasTouch: true });

async function login(page: Page) {
  await page.getByTestId("log-in").click();
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in", exact: true }).last().click();
  await expect(page.getByTestId("user-menu")).toBeVisible();
}

/** As admin, over the panel's own WebSocket: Pause agv-07, then Resume it, so its history has rows. */
async function pauseResume(page: Page) {
  const replies = await page.evaluate(async (password) => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    await new Promise((r) => (ws.onopen = r));
    const out: any[] = [];
    const reply = (action: string) => new Promise<any>((done) => {
      const on = (e: MessageEvent) => {
        const m = JSON.parse(e.data);
        if ((m.type === "ack" && m.action === action) || m.type === "error") { ws.removeEventListener("message", on); done(m); }
      };
      ws.addEventListener("message", on);
    });
    const authed = new Promise((done) => ws.addEventListener("message", (e) => JSON.parse(e.data).type === "auth" && done(null)));
    ws.send(JSON.stringify({ action: "LOGIN", username: "admin", password }));
    await authed;
    for (const action of ["PAUSE", "RESUME"]) {
      const got = reply(action);
      ws.send(JSON.stringify({ action, robot: "agv-07" }));
      out.push(await got);
    }
    ws.close();
    return out;
  }, PASSWORD);
  expect(replies.map((m) => m.type)).toEqual(["ack", "ack"]);
}

for (const theme of ["light", "dark"] as const) {
  test.describe(`${theme} theme`, () => {
    test("the tab bar: every tab on one row", async ({ page }) => {
      await page.goto(`/?theme=${theme}#fleet`);
      const tabs = page.getByRole("navigation", { name: "Sections" });
      await expect(tabs.getByRole("link")).toHaveCount(5);
      const tops = await tabs.getByRole("link").evaluateAll((ls) => ls.map((l) => Math.round(l.getBoundingClientRect().top)));
      expect(new Set(tops).size, `tab tops: ${tops.join(", ")}`).toBe(1);
      await expect(tabs).toHaveScreenshot(`tabs-${theme}.png`, { animations: "disabled" });
    });

    test("command history: each row on the panel's own surface, its text readable", async ({ page }) => {
      await page.goto(`/?theme=${theme}#fleet`);
      await login(page);
      await pauseResume(page);
      await page.goto(`/?theme=${theme}#robot/agv-07`);
      const row = page.getByTestId("audit").locator(".hist").filter({ hasText: "Pause" }).first(); // ours: the newest Pause
      await expect(row).toContainText("admin");
      await expect(row.locator(".status")).toContainText("Done"); // its outcome is in: until then the row reads Event
      await row.scrollIntoViewIfNeeded();
      // A button: without a background of its own, it took the browser's light grey, under white text in dark.
      expect(await row.evaluate((e) => getComputedStyle(e).backgroundColor)).toBe("rgba(0, 0, 0, 0)");
      await expect(row).toHaveScreenshot(`history-row-${theme}.png`, {
        animations: "disabled",
        mask: [row.locator(".mono.small"), row.locator(".status"), row.locator(".hist__wide")], // time, and what came of it
      });
    });
  });
}

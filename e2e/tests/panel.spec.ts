import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";
import { fault, pose } from "./sim";

const hero = (page: Page) => page.getByTestId("verdict");
const tile = (page: Page, label: string) => page.locator(`.vital[data-label="${label}"]`);
const value = (page: Page, label: string) => tile(page, label).locator(".vital__value");

/** The one robot's page: it opens from the Fleet tile, as there's no map here. */
async function detail(page: Page) {
  await page.goto("/#fleet");
  await page.locator(".ftile").first().click();
  await expect(hero(page)).toBeVisible();
}

test.describe.configure({ mode: "serial" });

test.beforeAll(() => {
  // The sim keeps running between test runs; start from a known state.
  fault("clear");
  fault("battery:90");
});

test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await expect(page.locator(".ftile").first()).toBeVisible();
  await expect(page.getByTestId("conn").first()).not.toContainText("Reconnecting");
});

test("the robot page shows live data from the robot", async ({ page }) => {
  await detail(page);
  await expect(hero(page)).toHaveAttribute("data-health", "ok");
  await expect(hero(page).locator(".verdict__reason")).toHaveCount(0); // an OK robot needs no reason
  await expect(value(page, "BATTERY")).toHaveText(/^\d+ %$/);
  await expect(value(page, "VOLTAGE")).toHaveText(/^2\d\.\d\d V$/);
  await expect(tile(page, "CPU TEMP")).toHaveAttribute("title", "/diagnostics");
  await expect(value(page, "CPU TEMP")).toHaveText(/^5\d °C$/);
});

test("topics tab lists the graph with rates and the latest message", async ({ page }) => {
  await page.getByRole("link", { name: "Topics" }).click();
  const odom = page.locator('.trow[data-topic="/odom"]');
  await expect(odom).toContainText("nav_msgs/msg/Odometry");
  await expect.poll(async () => parseFloat((await odom.locator(".num").textContent()) ?? "0")).toBeGreaterThan(5);
  await expect(page.locator('.trow[data-topic="/scan"]')).toBeVisible();
  await odom.click();
  await expect(page.locator(".message")).toContainText("pose:");
});

test("low battery raises a warning and logs it", async ({ page }) => {
  await detail(page);
  fault("battery:18");
  await expect(hero(page)).toHaveAttribute("data-health", "warn");
  await expect(hero(page)).toContainText("Battery low — 18 %. Send to dock soon.");
  await expect(tile(page, "BATTERY")).toContainText("▲ BATTERY");

  await page.getByRole("link", { name: "Activity" }).click();
  const low = page.locator(".arow[data-kind=warning]", { hasText: "Battery below 25 %" }).first();
  await expect(low).toBeVisible();
  // A robot's own warning: amber ▲ Warning, its status colour.
  await expect(low.locator('[data-level="warn"]')).toHaveText("▲Warning");
  await expect(low.locator('[data-level="warn"]')).toHaveClass(/tone-warn/);
  await expect(page.getByText("Robot status changed OK → WARNING").first()).toBeVisible();

  fault("battery:90");
  await detail(page);
  await expect(hero(page)).toHaveAttribute("data-health", "ok");
});

test("a diagnostics error is a fault", async ({ page }) => {
  await detail(page);
  fault("motor_fault");
  await expect(hero(page)).toHaveAttribute("data-health", "fault");
  await expect(hero(page)).toContainText("motor_right reports Overcurrent.");
  // In Activity: an error is a fault, red ◆ Fault, not an amber warning.
  await page.getByRole("link", { name: "Activity" }).click();
  const line = page.locator(".arow", { hasText: "motor_right: Overcurrent" }).first();
  await expect(line.locator('[data-level="fault"]')).toHaveText("◆Fault");
  await expect(line.locator('[data-level="fault"]')).toHaveClass(/tone-fault/);
  fault("clear");
  await detail(page);
  await expect(hero(page)).toHaveAttribute("data-health", "ok");
});

test("a silent robot goes stale, then recovers", async ({ page }) => {
  await detail(page);
  fault("silence:8");
  await expect(hero(page)).toHaveAttribute("data-health", "unknown");
  await expect(hero(page)).toContainText("STALE");
  await expect(hero(page)).toContainText(/No data for \d+ s/);
  await expect(hero(page)).toHaveAttribute("data-health", "ok", { timeout: 20_000 });
  await page.getByRole("link", { name: "Activity" }).click();
  await expect(page.getByText(/\/battery_state recovered after \d+ s/).first()).toBeVisible();
});

test("activity log filters and exports CSV", async ({ page }) => {
  await page.getByRole("link", { name: "Activity" }).click();
  // Browsers connecting and disconnecting are there only with "Show connections".
  await expect(page.locator(".arow", { hasText: "Browser connected" })).toHaveCount(0);
  await page.getByTestId("show-connections").check();
  await expect(page.locator(".arow", { hasText: "Browser connected" }).first()).toBeVisible();
  await page.getByTestId("show-connections").uncheck();
  await page.getByLabel("Status").selectOption("problems");
  const kinds = await page.locator(".arow[data-kind]").evaluateAll((rows) => rows.map((r) => r.getAttribute("data-kind")));
  expect(kinds.length).toBeGreaterThan(0);
  expect(new Set(kinds)).toEqual(new Set(["warning"]));

  await page.getByLabel("Status").selectOption("all");
  await page.getByTestId("export").click();
  const [download] = await Promise.all([
    page.waitForEvent("download"),
    page.getByRole("menuitem", { name: "CSV" }).click(),
  ]);
  const csv = await readFile((await download.path())!, "utf8");
  expect(csv.split("\n")[0]).toBe('"timestamp","type","event","source"');
  expect(csv).toContain('"warning","Battery below 25 %","/battery_state"');
  // A release candidate too (3.0.0-rc.3); on Styri Pro, its own version and then Core's.
  expect(csv).toMatch(/"state","(styri|Styri Pro) v\d+\.\d+\.\d+(-[\w.]+)? started( \(Core v\d+\.\d+\.\d+(-[\w.]+)?\))?"/);
});

test("with control off there are no control buttons", async ({ page }) => {
  await detail(page);
  await expect(page.getByTestId("stop-all")).toHaveCount(0);
  await expect(page.getByTestId("control-drawer")).toHaveCount(0);
  await expect(page.getByTestId("log-in")).toHaveCount(0);
  await page.getByTestId("user-menu").click();
  await expect(page.getByRole("menuitem", { name: "Configuration" })).toBeVisible();
  await expect(page.getByRole("menuitem", { name: "Users and settings" })).toHaveCount(0);
  await expect(page.getByRole("menuitem", { name: "Log out" })).toHaveCount(0);
});

test("view-only refuses control commands and the robot stays put", async ({ page }) => {
  const before = pose();
  const replies = await page.evaluate(async () => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    const got: any[] = [];
    await new Promise((r) => (ws.onopen = r));
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "error") got.push(m);
    };
    for (const msg of [{ action: "OPERATOR_STOP", robot: 0 }, { action: "GOAL", robot: 0, x: 1, y: 1 }, { action: "TELEOP", robot: 0, linear: 0.4, angular: 0 }]) {
      ws.send(JSON.stringify(msg));
    }
    await new Promise((r) => setTimeout(r, 1500));
    ws.close();
    return got;
  });
  expect(replies).toHaveLength(3);
  for (const r of replies) expect(r.error).toContain("view-only");
  const after = pose();
  expect(after.v).toBe(0);
  expect(Math.hypot(after.x - before.x, after.y - before.y)).toBeLessThan(0.01);
});

test("Incidents previews what Pilot adds, and records nothing in Core", async ({ page }) => {
  await page.goto("/#incidents");
  const box = page.getByTestId("incidents-locked");
  await expect(box.getByTestId("incidents-pilot")).toContainText("Incidents and replay · Pilot");
  await expect(box.getByTestId("incidents-noticed")).toHaveText(/^(Styri noticed \d+ stops? today\.|No stops today\.)$/);
  await expect(box).toContainText("Second-by-second replay of every robot");
  await expect(box).toContainText("$3,600 / YEAR · UP TO 20 ROBOTS · RUNS OFFLINE");
  await expect(box.getByRole("link", { name: "Start a Pilot" })).toHaveAttribute("href", "https://styri.dev/pricing");
});

test("the panel never requests anything from another origin", async ({ page, baseURL }) => {
  const foreign: string[] = [];
  page.on("request", (req) => {
    const url = new URL(req.url());
    if (url.origin !== new URL(baseURL!).origin && url.protocol !== "data:") foreign.push(req.url());
  });
  await page.goto("/");
  for (const name of ["Topics", "Activity", "Map", "Fleet"]) {
    await page.getByRole("link", { name }).click();
  }
  await page.waitForTimeout(1500);
  expect(foreign).toEqual([]);
});

test.describe("at 768 px", () => {
  test.use({ viewport: { width: 768, height: 1024 } });

  test("the robot page's vitals lay out 3 + 2", async ({ page }) => {
    await detail(page);
    // "Connected" can come before the first snapshot, and evaluateAll doesn't wait.
    await expect(page.locator(".vital")).toHaveCount(5);
    const tops = await page.locator(".vital").evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top)));
    expect(tops).toHaveLength(5);
    expect(new Set(tops.slice(0, 3)).size).toBe(1);
    expect(new Set(tops.slice(3)).size).toBe(1);
    expect(tops[3]).toBeGreaterThan(tops[0]);
  });
});

test.describe("on a phone (390 px)", () => {
  test.use({ viewport: { width: 390, height: 844 }, isMobile: true, hasTouch: true });

  test("a warning fits: no sideways scroll, numbers inside their tiles, one-row header", async ({ page }) => {
    await detail(page);
    fault("battery:18");
    await expect(hero(page)).toHaveAttribute("data-health", "warn");
    const m = await page.evaluate(() => ({
      vw: document.documentElement.clientWidth,
      scrollW: document.documentElement.scrollWidth,
      heroRight: document.querySelector(".verdict__word")!.getBoundingClientRect().right,
      spill: [...document.querySelectorAll(".vital")].filter((t) => {
        const v = t.querySelector(".vital__value") as HTMLElement;
        return v.scrollWidth > v.clientWidth + 1;
      }).map((t) => (t as HTMLElement).dataset.label),
      headerH: document.querySelector(".header")!.getBoundingClientRect().height,
      tabsFit: [...document.querySelectorAll(".tab")].every((t) => t.getBoundingClientRect().right <= document.documentElement.clientWidth),
      tabsAtBottom: document.querySelector(".tabs")!.getBoundingClientRect().bottom >= innerHeight - 1,
    }));
    fault("battery:90");
    expect(m.scrollW).toBe(m.vw);
    expect(m.heroRight).toBeLessThanOrEqual(m.vw);
    expect(m.spill).toEqual([]);
    expect(m.headerH).toBeLessThanOrEqual(64);
    expect(m.tabsFit).toBe(true);
    expect(m.tabsAtBottom).toBe(true);
  });
});

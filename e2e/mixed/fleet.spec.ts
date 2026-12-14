import { execSync } from "node:child_process";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, type Page, test } from "@playwright/test";
import { clean } from "./clean";

// The fleet list on Fleet and Map: All / Control / Listen with counts, attention first, search. And the
// control note, which collapses to one line after "Got it", on every page.
const PASSWORD = process.env.STYRI_ADMIN_PASSWORD ?? "styri-demo";

test.beforeEach(clean);
test.setTimeout(90_000);

async function login(page: Page) {
  await page.getByTestId("log-in").click();
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in", exact: true }).last().click();
  await expect(page.getByTestId("user-menu")).toBeVisible();
}

/** As admin, over the panel's own WebSocket: one robot into listen or control. */
async function setMode(page: Page, robot: string, mode: "listen" | "control") {
  const reply = await page.evaluate(async ({ robot, mode, password }) => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    await new Promise((r) => (ws.onopen = r));
    const got = new Promise<any>((done) => ws.addEventListener("message", (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "auth") ws.send(JSON.stringify({ action: "SET_MODE", robot, mode }));
      if ((m.type === "ack" && m.action === "SET_MODE") || m.type === "error") done(m);
    }));
    ws.send(JSON.stringify({ action: "LOGIN", username: "admin", password }));
    const m = await got;
    ws.close();
    return m;
  }, { robot, mode, password: PASSWORD });
  expect(reply.type).toBe("ack");
}

test("the filter: counts by mode, only that mode's robots, and the Map's Names switch in Key", async ({ page }) => {
  await page.goto("/#fleet");
  await login(page);
  await setMode(page, "agv-08", "listen");
  try {
    const filter = page.getByTestId("fleet-filter");
    await expect(filter.getByTestId("filter-count-all")).toHaveText("3");
    await expect(filter.getByTestId("filter-count-control")).toHaveText("2");
    await expect(filter.getByTestId("filter-count-listen")).toHaveText("1");
    await expect(filter.getByTestId("filter-note")).toContainText("listed first");

    await filter.locator('[data-filter="listen"]').click();
    await expect(page.locator(".ftile[data-robot]")).toHaveCount(1);
    await expect(page.locator('.ftile[data-robot="agv-08"]')).toBeVisible();
    await expect(filter.getByTestId("filter-note")).toContainText("1 of 3 shown");

    // 3.2 (D1): no toggle on the map. Names come on with the Names switch inside Key; a name shows on hover too.
    await page.goto("/#map");
    await expect(page.getByTestId("map-mode")).toHaveCount(0);
    await page.locator('button[data-robot="agv-07"]').hover();
    await expect(page.locator(".maplabel", { hasText: "agv-07" })).toHaveCount(1);
    await page.getByTestId("map-key").click();
    const names = page.getByTestId("key-names").getByRole("switch");
    await expect(names).not.toBeChecked();
    await names.check();
    for (const name of ["amr-01", "agv-07", "agv-08"]) await expect(page.locator(".maplabel", { hasText: name })).toHaveCount(1);
    await names.uncheck();
  } finally {
    await setMode(page, "agv-08", "control");
  }
});

test("the control note says each robot's mode decides, and after Got it it's one line on every page", async ({ page }) => {
  await page.goto("/#fleet");
  await page.evaluate(() => localStorage.removeItem("styri.controlNote"));
  await page.reload();
  const note = page.getByTestId("control-note");
  await expect(note).toContainText("Control is allowed on this panel · 3 in Control, 0 in Listen");
  await expect(note).toContainText("Each robot's own mode decides.");
  await note.getByRole("button", { name: "Got it" }).click();
  await expect(note).toHaveCount(0);
  for (const view of ["fleet", "map", "activity", "topics"]) {
    await page.goto(`/#${view}`);
    await expect(page.getByTestId("control-line")).toHaveText(/^Control allowed · 3 Control · 0 Listen/);
  }
  await page.getByTestId("control-line-info").click();
  await expect(page.getByTestId("control-line-more")).toContainText("Listen: another system gives its orders, and Styri sends it nothing.");
  await page.reload(); // remembered in this browser
  await expect(page.getByTestId("control-line")).toBeVisible();
  await expect(page.getByTestId("control-note")).toHaveCount(0);
});

test("Pause from Styri says who paused it", async ({ page }) => {
  await page.goto("/#fleet");
  await login(page);
  await page.locator('.ftile[data-robot="agv-07"]').click();
  const drawer = page.getByTestId("control-drawer");
  await drawer.getByRole("button", { name: "Send to…" }).first().click();
  const box = (await page.getByTestId("site-map").boundingBox())!;
  await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.3);
  await page.getByTestId("send-goal").click();
  await drawer.getByRole("button", { name: "Pause", exact: true }).click();
  await page.goto("/#fleet");
  const chip = page.locator('.ftile[data-robot="agv-07"]').getByTestId("paused");
  await expect(chip).toHaveText("❚❚ Paused");
  await expect(chip).toHaveAttribute("title", "Paused by admin, from Styri");
  await expect(page.locator('.ftile[data-robot="agv-07"]').getByTestId("paused-note")).toHaveCount(0); // that's for a robot in Listen
});

/** As admin, over the panel's own WebSocket: one robot's Run by label. */
async function setRunBy(page: Page, robot: string, runBy: string) {
  const reply = await page.evaluate(async ({ robot, runBy, password }) => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    await new Promise((r) => (ws.onopen = r));
    const got = new Promise<any>((done) => ws.addEventListener("message", (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "auth") ws.send(JSON.stringify({ action: "SET_RUN_BY", robot, run_by: runBy }));
      if ((m.type === "ack" && m.action === "SET_RUN_BY") || m.type === "error") done(m);
    }));
    ws.send(JSON.stringify({ action: "LOGIN", username: "admin", password }));
    const m = await got;
    ws.close();
    return m;
  }, { robot, runBy, password: PASSWORD });
  expect(reply.type).toBe("ack");
}

test("Run by: Styri in control, the label in listen, edited by an admin, shown as text", async ({ page }) => {
  await page.goto("/#fleet");
  await login(page);
  await setMode(page, "agv-08", "listen");
  try {
    const markup = "<b>FM</b><img src=x>";
    await page.goto("/#robot/agv-08");
    await expect(page.getByTestId("run-by")).toHaveText("Not set");
    await page.getByTestId("run-by-edit").click();
    await page.getByTestId("run-by-input").fill(markup);
    await page.getByTestId("run-by-save").click();
    const shown = page.getByTestId("run-by");
    await expect(shown).toHaveText(markup); // the characters themselves, not markup
    await expect(shown.locator("b, img")).toHaveCount(0);

    // Three robots here, so the fleet page shows big tiles, not the list: Pro's fleet e2e (four robots)
    // checks the list's Run by column. A robot in control is run by Styri, whatever its label.
    await page.goto("/#robot/agv-07");
    await expect(page.getByTestId("run-by")).toHaveText("Styri");

    // A Listen robot labelled Styri: the admin is warned, and it still listens.
    await setRunBy(page, "agv-08", "Styri");
    await page.goto("/#robot/agv-08");
    await expect(page.getByTestId("run-by")).toHaveText("Styri");
    await expect(page.getByTestId("run-by-conflict")).toContainText("but agv-08 is in Listen");
    await expect(page.getByTestId("mode-panel")).toHaveAttribute("data-mode", "listen");
  } finally {
    await setRunBy(page, "agv-08", "");
    await setMode(page, "agv-08", "control");
  }
});

test("Switch to control asks first when another system runs the robot, and not by name when it's Styri or not set", async ({ page }) => {
  await page.goto("/#fleet");
  await login(page);
  await setMode(page, "agv-08", "listen");
  try {
    // Run by another system: its name, and the conflict, before anything is sent.
    await setRunBy(page, "agv-08", "Fleet manager");
    await page.goto("/#robot/agv-08");
    await expect(page.getByTestId("mode-panel")).toHaveAttribute("data-mode", "listen");
    await page.getByTestId("mode-change").click();
    await expect(page.getByTestId("mode-conflict")).toHaveText("agv-08 is run by Fleet manager. Commands from Styri may conflict with it. Switch to control?");
    await page.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByTestId("mode-confirm")).toHaveCount(0);
    await page.waitForTimeout(1000);
    await expect(page.getByTestId("mode-panel")).toHaveAttribute("data-mode", "listen"); // Cancel sends nothing

    // Confirmed, it switches.
    await page.getByTestId("mode-change").click();
    await page.getByTestId("mode-yes").click();
    await expect(page.getByTestId("mode-panel")).toHaveAttribute("data-mode", "control");

    // Run by Styri, or not set: no named conflict, just the usual question.
    for (const label of ["Styri", ""]) {
      await setMode(page, "agv-08", "listen");
      await setRunBy(page, "agv-08", label);
      await page.goto("/#robot/agv-08");
      await page.getByTestId("mode-change").click();
      await expect(page.getByTestId("mode-confirm")).toContainText("Switch agv-08 to control?");
      await expect(page.getByTestId("mode-conflict")).toHaveCount(0);
      await page.getByRole("button", { name: "Cancel" }).click();
    }
  } finally {
    await setRunBy(page, "agv-08", "");
    await setMode(page, "agv-08", "control");
  }
});

/** agv-08's simulator, restarted reporting this VDA 5050 map id (plant-a is the graph's). */
function agv08OnMap(mapId: string) {
  const demo = `${dirname(fileURLToPath(import.meta.url))}/../../examples/mixed-fleet`;
  execSync("docker compose up -d agv-08", { cwd: demo, stdio: "ignore", timeout: 60_000, env: { ...process.env, AGV08_MAP_ID: mapId } });
}

test("a robot on another map is listed with its map, not drawn, and still counts", async ({ page }) => {
  agv08OnMap("plant-b");
  try {
    await page.goto("/#fleet");
    const tile = page.locator('.ftile[data-robot="agv-08"]');
    await expect(tile.getByTestId("other-map")).toHaveText("On another map: plant-b", { timeout: 30_000 });
    await expect(page.locator('.ftile[data-robot="agv-07"]').getByTestId("other-map")).toHaveCount(0);
    await expect(page.getByText("3 robots", { exact: false }).first()).toBeVisible(); // still counted

    await page.goto("/#map");
    await expect(page.locator('.marker[data-robot="agv-07"]')).toBeVisible();
    await expect(page.locator('.marker[data-robot="amr-01"]')).toBeVisible();
    await expect(page.locator('.marker[data-robot="agv-08"]')).toHaveCount(0);
    await page.getByTestId("map-key").click();
    await expect(page.getByTestId("key-other-map")).toHaveText("1 robot on another map: not drawn, see Fleet");

    // Its card, opened from Fleet (the key's last row goes there), says where it is.
    await page.getByTestId("key-other-map").click();
    await expect(page).toHaveURL(/#fleet$/);
    await tile.click();
    await expect(page.getByTestId("control-drawer").getByTestId("other-map")).toHaveText("On another map: plant-b");
  } finally {
    agv08OnMap("plant-a");
  }
  // Back on the site's map: drawn again, and no note.
  await page.goto("/#map");
  await expect(page.locator('.marker[data-robot="agv-08"]')).toBeVisible({ timeout: 30_000 });
  await page.goto("/#fleet");
  await expect(page.getByTestId("other-map")).toHaveCount(0);
});

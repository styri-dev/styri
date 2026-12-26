import { expect, type Page, test } from "@playwright/test";

import { execSync, spawn } from "node:child_process";
import { createReadStream } from "node:fs";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { clean } from "./clean";

const DEMO = `${dirname(fileURLToPath(import.meta.url))}/../../examples/mixed-fleet`;
const FAKE = `${DEMO}/../../e2e/mixed-fleet/fake_vehicle.py`;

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

/** A tile opens the Map with that robot's card. */
async function open(page: Page, robot: string) {
  await page.goto("/#fleet");
  await page.locator(`.ftile[data-robot="${robot}"]`).click();
  await expect(page.getByTestId("control-drawer")).toBeVisible();
}

/** Send to…, tap the map, and Send. */
async function sendSomewhere(page: Page) {
  await page.getByRole("button", { name: "Send to…" }).first().click();
  const box = (await page.getByTestId("site-map").boundingBox())!;
  await page.mouse.click(box.x + box.width * 0.5, box.y + box.height * 0.3);
  await expect(page.getByTestId("send-goal")).toBeVisible();
  await page.getByTestId("send-goal").click();
}

test("the fleet shows both protocols, one verdict each", async ({ page }) => {
  await page.goto("/");
  for (const name of ["amr-01", "agv-07", "agv-08"]) await expect(page.locator(`.ftile[data-robot="${name}"]`)).toBeVisible();
  await expect(page.locator(".badge-protocol", { hasText: "ROS 2" })).toHaveCount(1);
  await expect(page.locator(".badge-protocol", { hasText: "VDA 5050" })).toHaveCount(2);
});

test("without a login: Operator stop works, and everything else waits for one", async ({ page }) => {
  await open(page, "amr-01");
  await expect(page.getByRole("button", { name: "Log in to control" })).toBeVisible();
  await expect(page.getByText("Log in as an operator to send commands")).toBeVisible();
  await expect(page.getByText("Software stop, not a safety function").first()).toBeVisible();
  await expect(page.getByRole("button", { name: "Drive" })).toHaveCount(0);
  await page.getByTestId("operator-stop").click();
  await expect(page.getByTestId("notice")).toHaveCount(0);
  await page.goto("/#activity");
  await expect(page.getByText(/Operator stop from .* \(anonymous\)/).first()).toBeVisible();
});

test("a refused Operator stop says Refused by Styri in Activity, never Sent", async ({ page }) => {
  await page.goto("/");
  // Two stops without a login inside 2 s: the second is refused ("Stop already sent.") and never sent.
  const replies = await page.evaluate(async () => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    await new Promise((r) => (ws.onopen = r));
    const errors: string[] = [];
    ws.addEventListener("message", (e) => { const m = JSON.parse(e.data); if (m.type === "error") errors.push(m.error); });
    ws.send(JSON.stringify({ action: "OPERATOR_STOP", robot: "agv-07" }));
    ws.send(JSON.stringify({ action: "OPERATOR_STOP", robot: "agv-07" }));
    await new Promise((r) => setTimeout(r, 1000));
    ws.close();
    return errors;
  });
  expect(replies).toEqual(["Stop already sent."]);
  await login(page);
  await page.goto("/#activity");
  const row = page.locator(".arow", { hasText: "Stop already sent." }).first();
  await expect(row).toContainText("Operator stop");
  await expect(row.locator(".status")).toHaveText(/Refused by Styri/);
});

test("only the controls a robot supports: a VDA vehicle has no Drive", async ({ page }) => {
  await open(page, "agv-07");
  await login(page);
  await expect(page.getByRole("button", { name: "Send to…" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Drive" })).toHaveCount(0);
  await page.getByRole("button", { name: "Details" }).first().click();
  await expect(page.getByTestId("factsheet")).toContainText("virtual");
  await open(page, "amr-01");
  await page.getByRole("button", { name: "Drive" }).click();
  await expect(page.getByTestId("joystick")).toBeVisible();
});

test("holding the joystick drives, letting go stops, and it's in the command history", async ({ page }) => {
  await open(page, "amr-01");
  await login(page);
  await page.getByRole("button", { name: "Drive" }).click();
  const pad = page.getByTestId("joystick");
  await expect(page.getByTestId("joy-hint")).toHaveText("Hold to drive");
  const box = (await pad.boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2, box.y + 10);
  await expect(page.getByTestId("speed")).not.toHaveText(/^[+−]0\.00/);
  await page.waitForTimeout(500);
  await page.mouse.up();
  await expect(page.getByTestId("joy-hint")).toHaveText("Released — stopping");
  await page.getByRole("button", { name: "Done driving" }).click();
  await expect(page).toHaveURL(/#map$/); // R15: Drive was opened on the map, so Done goes back there, the robot still selected
  await expect(page.getByTestId("control-drawer")).toContainText("amr-01");
  await page.goto("/#robot/amr-01"); // its page has its history
  await expect(page.getByTestId("audit")).toContainText("Drive", { timeout: 10_000 });
});

test("the joystick: slow to start, live on the map, and it stops short of a rack with the stick still held", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/#map");
  await login(page);
  await page.locator('button[data-robot="amr-01"]').click();
  await page.getByRole("button", { name: "Drive" }).click();
  const speed = page.getByTestId("drive-speed");
  await expect(speed.getByRole("radio", { name: "Slow" })).toHaveAttribute("aria-checked", "true");
  await expect(page.getByTestId("drive-guard")).toContainText(/^Clear|Obstacle/, { timeout: 10_000 }); // its lidar is mapped
  await speed.getByRole("radio", { name: "Full" }).click();
  // Count the live poses while driving: between fleet messages (1 a second), the driven robot's pose comes 10 times a second.
  await page.evaluate(() => {
    (window as any).poses = 0;
    const ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onmessage = (e) => { if (JSON.parse(e.data).type === "poses") (window as any).poses++; };
    (window as any).counter = ws;
  });
  const box = (await page.getByTestId("joystick").boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width / 2, box.y + 8); // full ahead, and keep holding
  await page.waitForTimeout(2000);
  expect(await page.evaluate(() => (window as any).poses)).toBeGreaterThan(12);
  // Whichever way it faces, a rack or a wall is under 20 m away: it stops short, the stick still held.
  await expect(page.getByTestId("drive-guard")).toContainText("forward is off", { timeout: 60_000 });
  await expect(page.getByTestId("speed-real")).toHaveText(/robot [+−]0\.00 m\/s/, { timeout: 5_000 });
  await expect(page.getByTestId("speed")).not.toHaveText(/^[+−]0\.00/); // the stick still asks
  await page.mouse.up();
  await page.evaluate(() => (window as any).counter.close());
  await page.getByRole("button", { name: "Done driving" }).click();
});

/** Logged in over the panel's own WebSocket: send one message, then collect fleet messages until `until` says stop. */
async function command(page: Page, message: Record<string, unknown>) {
  return page.evaluate(async ({ password, message }) => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    await new Promise((r) => (ws.onopen = r));
    const reply = new Promise<any>((done) => ws.addEventListener("message", (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "auth") ws.send(JSON.stringify(message));
      if ((m.type === "ack" || m.type === "error") && m.action === message.action) done(m);
    }));
    ws.send(JSON.stringify({ action: "LOGIN", username: "admin", password }));
    const got = await reply;
    ws.close();
    return got;
  }, { password: PASSWORD, message });
}

async function robotNow(page: Page, name: string) {
  return page.evaluate(async (name) => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    const got = await new Promise<any>((done) => ws.addEventListener("message", (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "fleet") done(m.robots.find((r: any) => r.name === name));
    }));
    ws.close();
    return got;
  }, name);
}

test("Send to… a route: stops in order, a heading at the goal, and each stop shows", async ({ page }) => {
  test.setTimeout(240_000);
  await page.goto("/#map");
  await login(page);
  await page.locator('button[data-robot="amr-01"]').click();
  // The panel: two stops, a heading at the second.
  await page.getByRole("button", { name: "Send to…" }).first().click();
  const box = (await page.getByTestId("site-map").boundingBox())!;
  await page.mouse.click(box.x + box.width * 0.3, box.y + box.height * 0.5);
  await expect(page.getByTestId("send-heading-deg")).toHaveText("—"); // any, unless chosen
  await page.getByTestId("send-add-stop").click();
  await expect(page.getByText("Tap the next stop")).toBeVisible();
  await page.mouse.click(box.x + box.width * 0.6, box.y + box.height * 0.5);
  await expect(page.getByTestId("send-route")).toContainText(/1 point .* → 2 point /);
  await expect(page.getByTestId("send-stop")).toHaveCount(2);
  await page.getByRole("button", { name: "Turn left 45°" }).click();
  await expect(page.getByTestId("send-heading-deg")).toHaveText(/^\d+°$/);
  await expect(page.getByTestId("send-heading")).toHaveCount(1);
  await page.getByRole("button", { name: "Cancel", exact: true }).click();

  // The bridge: open-floor stops, so the test doesn't depend on where the taps fall.
  const sent = await command(page, { action: "GOAL", robot: "amr-01", replace: true,
    stops: [{ x: 2, y: 2 }, { x: 8, y: 2, theta: Math.PI / 2 }] });
  expect(sent.type, JSON.stringify(sent)).toBe("ack");
  await expect.poll(async () => (await robotNow(page, "amr-01")).command?.stop, { timeout: 90_000, intervals: [1000] }).toEqual([2, 2]);
  await expect(page.locator(".card__tasksum")).toContainText("stop 2 of 2");
  await expect.poll(async () => (await robotNow(page, "amr-01")).command?.status, { timeout: 90_000, intervals: [1000] }).toBe("done");
  const r = await robotNow(page, "amr-01");
  expect(Math.hypot(r.pose.x - 8, r.pose.y - 2)).toBeLessThan(0.3);
  expect(Math.abs(Math.atan2(Math.sin(r.pose.theta - Math.PI / 2), Math.cos(r.pose.theta - Math.PI / 2)))).toBeLessThan(0.1); // facing +y
});

test("a robot with a goal running: Send says Replace, and the bridge refuses a plain second goal", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/#map");
  await login(page);
  const far = await command(page, { action: "GOAL", robot: "amr-01", replace: true, x: 12, y: 6 });
  expect(far.type, JSON.stringify(far)).toBe("ack");
  await expect.poll(async () => (await robotNow(page, "amr-01")).task.state, { timeout: 30_000 }).toBe("active");
  const second = await command(page, { action: "GOAL", robot: "amr-01", x: 2, y: 2 });
  expect(second.error).toBe("This robot already has a goal. Replace it, or cancel it first.");
  await page.locator('button[data-robot="amr-01"]').click();
  await page.getByRole("button", { name: "Send to…" }).first().click();
  const box = (await page.getByTestId("site-map").boundingBox())!;
  await page.mouse.click(box.x + box.width * 0.3, box.y + box.height * 0.5);
  await expect(page.getByTestId("send-replaces")).toContainText("this replaces it");
  await expect(page.getByTestId("send-goal")).toHaveText("Replace");
  await page.getByRole("button", { name: "Cancel", exact: true }).click();
  expect((await command(page, { action: "CANCEL", robot: "amr-01" })).type).toBe("ack");
  await expect.poll(async () => (await robotNow(page, "amr-01")).task.state, { timeout: 30_000 }).not.toBe("active");
});

test("Replace asks first when another system runs the robot, and not by name when it's Styri or not set", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/#map");
  await login(page);
  const far = await command(page, { action: "GOAL", robot: "amr-01", replace: true, x: 12, y: 6 });
  expect(far.type, JSON.stringify(far)).toBe("ack");
  await expect.poll(async () => (await robotNow(page, "amr-01")).task.state, { timeout: 30_000 }).toBe("active");
  const order = (await robotNow(page, "amr-01")).command;
  const pick = async () => {
    // Tapping the selected robot again closes its card (3.2): tap it only when its card isn't up already.
    if ((await page.locator('button[data-robot="amr-01"]').getAttribute("aria-pressed")) !== "true") await page.locator('button[data-robot="amr-01"]').click();
    await page.getByRole("button", { name: "Send to…" }).first().click();
    const box = (await page.getByTestId("site-map").boundingBox())!;
    await page.mouse.click(box.x + box.width * 0.3, box.y + box.height * 0.5);
  };
  try {
    expect((await command(page, { action: "SET_RUN_BY", robot: "amr-01", run_by: "Fleet manager" })).type).toBe("ack");
    await pick();
    await page.getByTestId("send-goal").click(); // Replace: asks, sends nothing yet
    await expect(page.getByTestId("replace-conflict")).toHaveText(
      "amr-01 is run by Fleet manager. Replacing its order cancels that system's order. Replace anyway?");
    // The 3.1.1 Control confirmation pattern: its order now, then Cancel (outlined) and Replace order (ink).
    await expect(page.getByTestId("replace-current")).toContainText("Its order now");
    await expect(page.getByTestId("replace-yes")).toHaveText("Replace order");
    await expect(page.getByTestId("send-goal")).toHaveCount(0);
    await page.getByRole("button", { name: "Cancel", exact: true }).click();
    await page.waitForTimeout(1000);
    expect((await robotNow(page, "amr-01")).command).toEqual(order); // Cancel sent nothing

    // Run by Styri, or not set: Replace sends at once, as before.
    for (const label of ["Styri", ""]) {
      expect((await command(page, { action: "SET_RUN_BY", robot: "amr-01", run_by: label })).type).toBe("ack");
      await pick();
      await expect(page.getByTestId("send-goal")).toHaveText("Replace");
      await page.getByRole("button", { name: "Cancel", exact: true }).click();
      await expect(page.getByTestId("replace-conflict")).toHaveCount(0);
    }
  } finally {
    await command(page, { action: "SET_RUN_BY", robot: "amr-01", run_by: "" });
    expect((await command(page, { action: "CANCEL", robot: "amr-01" })).type).toBe("ack");
  }
});

test("Send to…, one tap on the map, one Send: a VDA vehicle snaps to a node, and the steps show", async ({ page }) => {
  await page.goto("/#map");
  await login(page);
  await page.locator('button[data-robot="agv-07"]').click();
  await sendSomewhere(page);
  await expect(page.getByTestId("notice")).toHaveCount(0);
  await expect(page.locator(".card__tasksum .status")).toContainText(/Running|Done/, { timeout: 10_000 });
});

test("picking a destination, a tap on a robot is still a tap on the map", async ({ page }) => {
  await page.goto("/#map");
  await login(page);
  await page.locator('button[data-robot="agv-07"]').click();
  await page.getByRole("button", { name: "Send to…" }).first().click();
  const box = (await page.locator('button[data-robot="agv-07"]').boundingBox())!;
  await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
  await expect(page.getByTestId("send-goal")).toBeVisible();
});

test("a paused robot offers Resume, not Send to…, and the bridge refuses one anyway", async ({ page }) => {
  await page.goto("/#map");
  await login(page);
  await page.locator('button[data-robot="agv-08"]').click();
  await page.getByTestId("operator-stop").click();
  await expect(page.getByRole("button", { name: "Resume", exact: true })).toBeVisible({ timeout: 10_000 });
  await expect(page.getByRole("button", { name: "Send to…" })).toHaveCount(0);
  const refusal = await page.evaluate(async (password) => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    await new Promise((r) => (ws.onopen = r));
    const got = new Promise<string>((done) => ws.addEventListener("message", (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "auth") ws.send(JSON.stringify({ action: "GOAL", robot: "agv-08", node: "n3" }));
      if (m.type === "error") done(m.error);
    }));
    ws.send(JSON.stringify({ action: "LOGIN", password }));
    const text = await got;
    ws.close();
    return text;
  }, PASSWORD);
  expect(refusal).toBe("This robot is paused. Press Resume first.");
  // Activity has no Reason column: the reason is a quieter second line under the command.
  await page.goto("/#activity");
  await expect(page.locator(".arow__grid--head")).not.toContainText("REASON");
  const note = page.getByTestId("activity-note").filter({ hasText: "This robot is paused. Press Resume first." }).first();
  await expect(note).toBeVisible();
  const row = page.locator(".arow").filter({ has: note });
  await expect(row).toContainText("agv-08");
  const [cmd, line] = await Promise.all([row.locator(".arow__grid .strong").last().boundingBox(), note.boundingBox()]);
  expect(line!.y).toBeGreaterThan(cmd!.y); // under the command, not beside it
  expect(Math.abs(line!.x - cmd!.x)).toBeLessThan(2);
});

test("the demo's map editor saves out of the box", async ({ page }) => {
  await page.goto("/#map");
  await login(page);
  await expect(page.locator("[data-node]").first()).toBeVisible();
  const before = await page.locator("[data-node]").count();
  await page.getByTestId("edit-graph").click();
  await page.getByTestId("tool-add").click();
  const box = (await page.getByTestId("site-map").boundingBox())!;
  // A clear spot each time: a tap on an existing node doesn't add one.
  await page.mouse.click(box.x + box.width * (0.08 + 0.09 * (before % 10)), box.y + box.height * 0.97);
  await page.getByTestId("save-graph").click();
  await expect(page.getByTestId("edit-graph")).toBeVisible();
  await expect(page.getByTestId("graph-error")).toHaveCount(0);
  await page.reload();
  await expect(page.locator("[data-node]")).toHaveCount(before + 1);
});

test("an offline robot says OFFLINE on every screen, never OK", async ({ page }) => {
  execSync("docker compose stop -t 1 agv-08", { cwd: DEMO, stdio: "ignore" });
  await page.goto("/#fleet");
  const tile = page.locator('.ftile[data-robot="agv-08"]');
  await expect(tile).toHaveAttribute("data-health", "unknown", { timeout: 15_000 });
  await expect(tile).toContainText("⊘OFFLINE");
  await expect(tile).toContainText(/Offline since \d\d:\d\d\. VDA 5050 connection lost\./);
  await tile.click();
  await expect(page.getByTestId("card-verdict")).toHaveAttribute("data-health", "unknown");
  await expect(page.getByTestId("card-verdict")).toContainText("OFFLINE");
});

test("a robot that won't stop: its health stays, one alert says so, the card turns red", async ({ page }) => {
  execSync("docker compose stop -t 1 agv-07", { cwd: DEMO, stdio: "ignore" });
  const fake = spawn("docker", ["compose", "exec", "-T", "styri", "/ros_entrypoint.sh", "python3", "-"],
    { cwd: DEMO, stdio: ["pipe", "ignore", "ignore"] });
  createReadStream(FAKE).pipe(fake.stdin);
  await page.goto("/#fleet");
  await expect(page.locator('.ftile[data-robot="agv-07"]')).toHaveAttribute("data-task", "active", { timeout: 10_000 });
  await page.locator('.ftile[data-robot="agv-07"]').click();
  await page.getByTestId("operator-stop").click();
  await expect(page.getByTestId("stop-label")).toHaveText("Stop sent…");
  await expect(page.getByTestId("stop-status")).toHaveText("Waiting for agv-07");
  await expect(page.getByTestId("stop-alert")).toHaveText("◆ Stop NOT confirmed: still moving — use the robot's own stop button", { timeout: 20_000 });
  await expect(page.getByTestId("stop-status")).toHaveText("Tap to retry");
  await expect(page.getByTestId("card-verdict")).toHaveAttribute("data-health", "ok"); // health is health
  await expect(page.getByTestId("control-drawer")).toHaveClass(/is-stop-failed/);
  fake.kill();
});

test("a stop that works says Stopped, and the card stays as it was", async ({ page }) => {
  await page.goto("/#fleet");
  await page.locator('.ftile[data-robot="agv-08"]').click();
  await page.getByTestId("operator-stop").click();
  await expect(page.getByTestId("stop-label")).toHaveText("Stopped", { timeout: 10_000 });
  await expect(page.getByTestId("stop-status")).toHaveText(/^Stopped at \d\d:\d\d:\d\d · robot is paused$/);
  await expect(page.getByTestId("control-drawer")).not.toHaveClass(/is-stop-failed/);
});

test("a robot that goes silent: No reply, the card turns red, its health stays", async ({ page }) => {
  execSync("docker compose stop -t 1 agv-07", { cwd: DEMO, stdio: "ignore" });
  const fake = spawn("docker", ["compose", "exec", "-T", "-e", "FAKE_SECONDS=5", "styri", "/ros_entrypoint.sh", "python3", "-"],
    { cwd: DEMO, stdio: ["pipe", "ignore", "ignore"] });
  createReadStream(FAKE).pipe(fake.stdin);
  await page.goto("/#robot/agv-07");
  await page.waitForTimeout(7000); // it has stopped talking, and still looks online
  await page.getByTestId("operator-stop").click();
  await expect(page.getByTestId("stop-alert")).toContainText("No reply from robot", { timeout: 8000 });
  await expect(page.getByTestId("stop-alert")).toContainText("use the robot's own stop button");
  fake.kill();
});

test("after Stop all, the banner slims to one line with a ■ Stopped chip per robot, and only says paused if every robot is", async ({ page }) => {
  await page.goto("/#fleet");
  const stop = page.getByTestId("stop-all");
  await stop.scrollIntoViewIfNeeded();
  const b = (await stop.boundingBox())!;
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
  await page.mouse.down();
  await page.waitForTimeout(1200);
  await page.mouse.up();
  const banner = page.getByTestId("stop-all-banner");
  await expect(banner).toContainText("All stopped", { timeout: 15_000 });
  await expect(banner).not.toContainText("robots paused"); // amr-01 is ROS 2: it stops without pausing
  // The design's fleet banner: one chip per robot it stopped, each ■ Stopped.
  const chips = banner.getByTestId("stop-all-chip");
  await expect(chips).not.toHaveCount(0);
  for (const chip of await chips.all()) await expect(chip).toHaveAttribute("data-stop", "stopped");
  await banner.getByRole("button", { name: "Dismiss" }).click();
  await expect(banner).toHaveCount(0);
});

test("anonymous viewing off: a stranger gets a login and no robots", async ({ page, browser }) => {
  await page.goto("/");
  await login(page);
  // The session cookie is set just after login, and these connections need it.
  await expect.poll(async () => (await page.context().cookies()).some((c) => c.name === "styri_session")).toBe(true);
  const anonymousView = (value: boolean) => page.evaluate((on) => new Promise<void>((done, fail) => {
    const ws = new WebSocket(`ws://${location.host}/ws`);
    ws.onopen = () => ws.send(JSON.stringify({ action: "SWITCHES", anonymous_view: on }));
    ws.onmessage = (e) => {
      const m = JSON.parse(e.data);
      if (m.type === "users") { ws.close(); done(); }
      if (m.type === "error") { ws.close(); fail(new Error(m.error)); }
    };
    ws.onclose = () => fail(new Error("closed with no reply"));
  }), value);
  await anonymousView(false);
  try {
    const stranger = await (await browser.newContext()).newPage();
    await stranger.goto("/");
    await expect(stranger.getByLabel("Password")).toBeVisible();
    await stranger.waitForTimeout(2500);
    const text = await stranger.locator("body").innerText();
    for (const name of ["amr-01", "agv-07", "agv-08"]) expect(text).not.toContain(name);
    await stranger.close();
  } finally {
    await anonymousView(true);
  }
});

test("Stop all: a tap does nothing, a one-second hold stops the fleet", async ({ page }) => {
  await page.goto("/#activity");
  const stops = page.getByText(/Operator stop from/);
  await expect(page.locator(".tab--active")).toContainText("Activity");
  await page.waitForTimeout(1000);
  // The last Stop all is the bridge's, so a new page sees it until dismissed.
  const last = page.getByTestId("stop-all-banner");
  if (await last.isVisible()) await last.getByRole("button", { name: "Dismiss" }).click();
  const before = await stops.count();
  const box = (await page.getByTestId("stop-all").boundingBox())!;
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
  await page.mouse.down();
  await page.waitForTimeout(300);
  await expect(page.getByTestId("stop-all")).toContainText("Keep holding");
  await page.mouse.up();
  await page.waitForTimeout(1200);
  expect(await stops.count()).toBe(before);
  await expect(page.getByTestId("stop-all-banner")).toHaveCount(0);
  await page.mouse.down();
  await page.waitForTimeout(1200);
  await page.mouse.up();
  await expect.poll(() => stops.count()).toBeGreaterThan(before);
  await expect(page.getByTestId("stop-all-banner")).toContainText("All stopped");
});

for (const [width, height] of [[1440, 900], [834, 1112], [390, 844]]) {
  test(`at ${width} px, Drive opens the robot's page with the pad in view, and the map card says it's being driven`, async ({ page }) => {
    await page.setViewportSize({ width, height });
    await open(page, "amr-01");
    await login(page);
    if (width < 768) await page.getByTestId("sheet-grab").click();
    await page.getByRole("button", { name: "Drive" }).click();
    await expect(page).toHaveURL(/#robot\/amr-01$/);
    const pad = page.getByTestId("joystick");
    await expect(pad).toBeVisible();
    // Desktop: the right column. Tablet: a dock stuck to the bottom. Phone: the drive controls first. No scrolling to reach it.
    const box = (await pad.boundingBox())!;
    expect(box.y).toBeGreaterThanOrEqual(0);
    expect(box.y + box.height).toBeLessThanOrEqual(height);
    await expect(page.getByTestId("operator-stop")).toBeInViewport();
    await expect(page.getByTestId("drive-done")).toBeInViewport();
    await expect(page.getByTestId("drive-speed")).toBeInViewport({ ratio: 1 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
    if (width >= 768) {
      // Back to the map by the crumb, still driving: the card shows the driving state and the way back to the pad.
      await page.locator(".detail__crumb .btn-back").click();
      await expect(page).toHaveURL(/#map$/);
      await expect(page.getByTestId("control-drawer")).toContainText("Driven by admin (you)");
      await expect(page.getByRole("button", { name: "Send to…" })).toHaveCount(0);
      await page.getByTestId("open-drive").click();
      await expect(page).toHaveURL(/#robot\/amr-01$/);
    }
    await page.getByTestId("drive-done").click();
    await expect(pad).toHaveCount(0);
    await expect(page).toHaveURL(/#map$/);
    await expect(page.getByTestId("control-drawer")).toContainText("amr-01");
  });
}

// R15: whatever way the operator leaves Drive, with the stick still held, the panel sends TELEOP_RELEASE (the bridge
// turns it into zero velocity at once: bridge/tests/test_control.py) before the page changes, and no TELEOP after it.
interface Sent { action: string; hash: string; pad: boolean }
const WAYS_OUT: [string, { width: number; height: number }, (page: Page) => Promise<unknown>, RegExp][] = [
  ["Done on a phone", { width: 390, height: 844 }, (p) => p.getByTestId("drive-done").click(), /#robot\/amr-01$/],
  ["a swipe down on the phone's bar", { width: 390, height: 844 }, async (p) => {
    const b = (await p.getByTestId("drive-bar").boundingBox())!;
    await p.mouse.move(b.x + b.width / 2, b.y + 10);
    await p.mouse.down();
    await p.mouse.move(b.x + b.width / 2, b.y + 90, { steps: 4 });
    await p.mouse.up();
  }, /#robot\/amr-01$/],
  ["Done on a tablet", { width: 834, height: 1112 }, (p) => p.getByTestId("drive-done").click(), /#robot\/amr-01$/],
  ["the browser's Back (and the swipe from the edge)", { width: 390, height: 844 }, (p) => p.goBack(), /#fleet$/],
  ["the page's own back", { width: 834, height: 1112 }, (p) => p.getByTestId("robot-back").click(), /#fleet$/],
  ["another tab of the panel", { width: 834, height: 1112 }, (p) => p.locator('.tab[data-tab="activity"]').click(), /#activity$/],
  ["the logo", { width: 390, height: 844 }, (p) => p.getByTestId("logo-home").click(), /#fleet$/],
  ["the browser hiding the page", { width: 390, height: 844 }, (p) => p.evaluate(() => {
    Object.defineProperty(document, "hidden", { value: true, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
  }), /#robot\/amr-01$/],
  ["the browser leaving the page", { width: 390, height: 844 }, (p) => p.evaluate(() => { window.dispatchEvent(new Event("pagehide")); }), /#robot\/amr-01$/],
];
for (const [way, viewport, leave, lands] of WAYS_OUT) {
  test(`R15: leaving Drive by ${way} sends zero velocity first`, async ({ page }) => {
    await page.setViewportSize(viewport);
    await page.addInitScript(() => {
      const log: Sent[] = [];
      (window as any).sent = log;
      const send = WebSocket.prototype.send;
      WebSocket.prototype.send = function (data) {
        const action = typeof data === "string" ? JSON.parse(data).action : "";
        if (String(action).startsWith("TELEOP")) log.push({ action, hash: location.hash, pad: !!document.querySelector('[data-testid="joystick"]') });
        send.call(this, data);
      };
    });
    await page.goto("/#fleet");
    await login(page);
    await page.goto("/#robot/amr-01");
    await page.getByTestId("drive-open").click();
    await expect(page.getByTestId("joystick")).toBeVisible();
    await page.keyboard.down("a"); // turning on the spot is always free
    const sent = () => page.evaluate(() => (window as any).sent as Sent[]);
    await expect.poll(async () => (await sent()).filter((m) => m.action === "TELEOP").length).toBeGreaterThan(4);
    await leave(page);
    await page.waitForTimeout(500); // the key is still down
    const log = await sent();
    const at = log.findIndex((m) => m.action === "TELEOP_RELEASE");
    expect(at, "a release was sent").toBeGreaterThan(0);
    expect(log[at].pad, "before the drive page went").toBe(true);
    expect(log.slice(at).filter((m) => m.action === "TELEOP"), "nothing drives it after that").toEqual([]);
    await expect(page).toHaveURL(lands);
    await page.keyboard.up("a");
  });
}

test("R15: Done goes back to where Drive was opened", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, "amr-01");
  await login(page);
  await page.getByTestId("sheet-grab").click();
  await page.getByRole("button", { name: "Drive" }).click();
  const bar = (await page.getByTestId("drive-bar").boundingBox())!;
  expect(bar.height).toBeLessThanOrEqual(44);
  await page.getByTestId("drive-done").click();
  await expect(page).toHaveURL(/#map$/);
  await expect(page.getByTestId("control-drawer")).toContainText("amr-01");
  await page.goto("/#robot/amr-01");
  await page.getByTestId("drive-open").click();
  await page.getByTestId("drive-done").click();
  await expect(page).toHaveURL(/#robot\/amr-01$/);
  await expect(page.getByTestId("drive-open")).toBeVisible();
});

test("at 390 px the joystick is a real touch target and the page doesn't scroll sideways", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, "amr-01");
  await login(page);
  await page.getByTestId("sheet-grab").click();
  await page.getByRole("button", { name: "Drive" }).click();
  const pad = page.getByTestId("joystick");
  await expect(pad).toBeVisible();
  const box = (await pad.boundingBox())!;
  expect(box.width).toBeGreaterThanOrEqual(160);
  expect(await pad.evaluate((el) => getComputedStyle(el).touchAction)).toBe("none");
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBeLessThanOrEqual(0);
});

/** As admin, over the panel's own WebSocket: one robot into listen or control. */
async function setMode(page: Page, robot: string, mode: "listen" | "control") {
  const reply = await command(page, { action: "SET_MODE", robot, mode });
  expect(reply.type).toBe("ack");
}

test("a Listen robot has no Operator stop, Send to…, Pause or Drive, on its card or its page", async ({ page }) => {
  await page.goto("/#map");
  await login(page);
  await setMode(page, "agv-08", "listen");
  try {
    for (const where of ["card", "page"]) {
      if (where === "card") {
        await page.goto("/#map");
        await page.locator('button[data-robot="agv-08"]').click();
      } else {
        await page.goto("/#robot/agv-08");
      }
      const card = page.getByTestId("control-drawer");
      await expect(card).toContainText("Styri sends it nothing, on any path");
      await expect(card.getByTestId("operator-stop")).toHaveCount(0);
      for (const name of ["Send to…", "Pause", "Resume", "Drive", "Cancel task"]) {
        await expect(card.getByRole("button", { name, exact: true })).toHaveCount(0);
      }
    }
    // A Control robot beside it still has them.
    await page.goto("/#map");
    await page.locator('button[data-robot="agv-07"]').click();
    await expect(page.getByTestId("control-drawer").getByTestId("operator-stop")).toBeVisible();
  } finally {
    await setMode(page, "agv-08", "control");
  }
});

test("Stop all stops only the robots in Control, and says the Listen ones were left out", async ({ page }) => {
  await page.goto("/#fleet");
  await login(page);
  await setMode(page, "agv-08", "listen");
  try {
    const last = page.getByTestId("stop-all-banner");
    if (await last.isVisible()) await last.getByRole("button", { name: "Dismiss" }).click();
    const before = { listen: (await robotNow(page, "agv-08")).stop_at, control: (await robotNow(page, "agv-07")).stop_at };
    const since = Date.now() - 2_000; // this Stop all only, not one from an earlier test
    const b = (await page.getByTestId("stop-all").boundingBox())!;
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await page.mouse.down();
    await page.waitForTimeout(1200);
    await page.mouse.up();
    const banner = page.getByTestId("stop-all-banner");
    await expect(banner).toContainText("All stopped", { timeout: 15_000 });
    await expect(banner.getByTestId("stop-all-listen")).toHaveText("Listen robots were not included: Styri sends them nothing.");
    // One chip per robot it stopped; none for the Listen robot.
    await expect(banner.locator('[data-testid="stop-all-chip"][data-robot="agv-07"]')).toHaveAttribute("data-stop", "stopped");
    await expect(banner.locator('[data-testid="stop-all-chip"][data-robot="agv-07"]')).toContainText("■ Stopped");
    await expect(banner.locator('[data-testid="stop-all-chip"][data-robot="agv-08"]')).toHaveCount(0);
    await expect.poll(async () => (await robotNow(page, "agv-07")).stop_at).not.toBe(before.control);
    expect((await robotNow(page, "agv-08")).stop_at).toBe(before.listen); // nothing sent to it
    const audit = await page.evaluate(async (password) => {
      const ws = new WebSocket(`ws://${location.host}/ws`);
      await new Promise((r) => (ws.onopen = r));
      const got = new Promise<any>((done) => ws.addEventListener("message", (e) => {
        const m = JSON.parse(e.data);
        if (m.type === "auth") ws.send(JSON.stringify({ action: "AUDIT" }));
        if (m.type === "audit") done(m);
      }));
      ws.send(JSON.stringify({ action: "LOGIN", username: "admin", password }));
      const m = await got;
      ws.close();
      return m.rows ?? [];
    }, PASSWORD);
    const stopped = audit.filter((a: any) => a.command === "OPERATOR_STOP" && new Date(a.time).getTime() > since).map((a: any) => String(a.robot));
    expect(stopped.some((r: string) => /(^|\/)agv-07$/.test(r))).toBe(true);
    expect(stopped.some((r: string) => /(^|\/)agv-08$/.test(r))).toBe(false);
  } finally {
    await setMode(page, "agv-08", "control");
  }
});

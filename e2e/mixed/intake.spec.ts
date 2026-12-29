import { expect, type Page, test } from "@playwright/test";
import { clean } from "./clean";

// What the panel shows for two robots the demo doesn't have: one that speaks VDA 5050 1.1, and one that's on
// another ROS 2 domain. The real panel and bridge; only these facts are written into the messages on their way.
// That the bridge sends them, and refuses the commands: e2e/intake (test_01_versions.py, test_09_ros2.py).
const PASSWORD = process.env.STYRI_ADMIN_PASSWORD ?? "styri-demo";
const WHY = "VDA 5050 1.1: Listen only in this version";
const DOMAIN = "Nothing on domain 42, but there is ROS 2 on domain 7. If that's the robot, set domain_id: 7 for it in styri.yaml, "
  + "or ROS_DOMAIN_ID=7, and restart Styri.";
const NONE = { can_teleop: false, can_waypoint: false, can_pause: false, can_cancel: false, can_stop: false };

test.beforeEach(clean);

async function rewrite(page: Page, robot: string, change: Record<string, unknown>) {
  await page.routeWebSocket(/\/ws$/, (ws) => {
    const server = ws.connectToServer();
    server.onMessage((raw) => {
      const m = JSON.parse(String(raw));
      if (m.type === "fleet") for (const r of m.robots) if (r.name === robot) Object.assign(r, change);
      ws.send(JSON.stringify(m));
    });
  });
}

test("a VDA 5050 1.1 robot: the switch is off, with the reason, for an admin too, and there's nothing to press", async ({ page }) => {
  await rewrite(page, "agv-07", { listen_only: WHY, protocol_version: "1.1", control_mode: "listen", capabilities: NONE });
  await page.goto("/#fleet");
  await page.getByTestId("log-in").click();
  await page.getByLabel("Username").fill("admin");
  await page.getByLabel("Password").fill(PASSWORD);
  await page.getByRole("button", { name: "Log in", exact: true }).last().click();
  await expect(page.getByTestId("user-menu")).toBeVisible();
  await page.goto("/#robot/agv-07");
  await expect(page.getByTestId("mode-panel")).toHaveAttribute("data-mode", "listen");
  await expect(page.getByTestId("listen-only")).toHaveText(`${WHY}.`);
  await expect(page.getByTestId("mode-change")).toBeDisabled();
  await expect(page.getByTestId("operator-stop")).toHaveCount(0);
  await page.goto("/#robot/agv-08"); // the robot beside it is as it was
  await expect(page.getByTestId("mode-change")).toBeEnabled();
  await expect(page.getByTestId("listen-only")).toHaveCount(0);
});

test("a ROS 2 robot on another domain: its fleet tile says which, not just that it's waiting", async ({ page }) => {
  await rewrite(page, "amr-01", { verdict: "WAITING", reason: "Waiting for first message", ros_problem: DOMAIN, last_seen: null });
  await page.goto("/#fleet");
  await expect(page.locator('.ftile[data-robot="amr-01"]')).toContainText(DOMAIN);
  await rewrite(page, "amr-01", { verdict: "WAITING", reason: "Waiting for first message", ros_problem: null, last_seen: null });
  await page.reload();
  await expect(page.locator('.ftile[data-robot="amr-01"]')).toContainText("Waiting for first message");
});

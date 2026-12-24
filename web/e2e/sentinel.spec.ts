import { expect, test, type Page } from "@playwright/test";

const TASK = "Compare incident PM-2026-034 with runbook RB-001 and raise an alert if steps were missed";

async function startTask(page: Page) {
  await page.goto("/ui/it-ops/agent");
  await page.getByLabel("Task").fill(TASK);
  await page.getByRole("button", { name: "Start task" }).click();
  const approval = page.getByRole("region", { name: "The agent wants to run create_alert" });
  await expect(approval).toBeVisible();
  return approval;
}

test("the root opens the first pack and packs can be switched", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/ui\/it-ops\/ask$/);
  await expect(page.getByRole("heading", { name: "Ask IT Operations" })).toBeVisible();
  await page.getByLabel("Pack").selectOption("qhse");
  await expect(page).toHaveURL(/\/ui\/qhse\/ask$/);
  await expect(page.getByRole("heading", { name: "Ask QHSE Compliance" })).toBeVisible();
});

test("an answer links each marker to a quoted source", async ({ page }) => {
  await page.goto("/ui/it-ops/ask");
  await page.getByLabel("Question").fill("What happens when the connection pool is exhausted?");
  await page.getByRole("button", { name: "Ask" }).click();
  const sources = page.getByRole("list", { name: "Sources" });
  await expect(sources.getByRole("listitem")).toHaveCount(1);
  await expect(sources.locator("blockquote")).not.toBeEmpty();
  const marker = page.getByRole("link", { name: "Source 1" });
  await marker.hover();
  await expect(sources.getByRole("listitem").first()).toHaveClass(/active/);
});

test("a question the documents cannot answer says so", async ({ page }) => {
  await page.goto("/ui/it-ops/ask");
  await page.getByLabel("Question").fill("How many unicorns does the platform team own?");
  await page.keyboard.press("Enter");
  await expect(page.getByText("Nothing in them answers the question")).toBeVisible();
  await expect(page.getByRole("list", { name: "Sources" })).toHaveCount(0);
});

test("an uploaded document is indexed and its fields shown", async ({ page }) => {
  const name = `PM-2026-099-e2e-${Date.now()}.md`;
  await page.goto("/ui/it-ops/documents");
  await page.getByLabel("Type").selectOption("postmortem");
  await page.getByLabel("File").setInputFiles({
    name,
    mimeType: "text/markdown",
    buffer: Buffer.from(
      "# PM-2026-099 Search outage\n\nincident_id: PM-2026-099\n\nseverity: SEV4\n\n" +
        "incident_date: 2026-01-05\n\nroot_cause_category: capacity\n\nThe search cluster ran out of disk.\n",
    ),
  });
  await page.getByRole("button", { name: "Upload" }).click();
  await expect(page.getByText(new RegExp(`Indexed ${name} into \\d+ passages`))).toBeVisible();
  const row = page.getByRole("row", { name: new RegExp(name) });
  await row.getByRole("button", { name: /Show \d+ fields/ }).click();
  await expect(page.getByRole("definition").filter({ hasText: "PM-2026-099" })).toBeVisible();
  await expect(page.getByText(/raised \d+ alert/)).toHaveCount(0);
});

test("an approved action runs and raises the alert", async ({ page }) => {
  const approval = await startTask(page);
  await expect(approval.getByText("PM-2026-034 skipped step 3 of RB-001")).toBeVisible();
  await approval.getByLabel("Comment for the run log (optional)").fill("Checked the runbook");
  await approval.getByRole("button", { name: "Approve and run" }).click();

  await expect(page.locator(".run-header .status")).toHaveText("Completed");
  await expect(page.getByText("Step 3 of RB-001, checking recent changes first, was skipped.")).toBeVisible();
  await expect(page.getByText("Approved by anonymous. Checked the runbook")).toBeVisible();
  await expect(page.getByText("Ran create_alert")).toBeVisible();
  await expect(page.locator(".change.applied")).toContainText("create_alert made after approval");

  await page.getByRole("link", { name: "Alerts" }).click();
  const alert = page.getByRole("listitem").filter({ hasText: "Raised by the agent after approval" }).first();
  await expect(alert).toContainText("PM-2026-034 skipped step 3 of RB-001");
});

test("a rejected action is never run", async ({ page }) => {
  const approval = await startTask(page);
  await approval.getByRole("button", { name: "Reject" }).click();
  await expect(page.locator(".run-header .status")).toHaveText("Completed");
  await expect(page.getByText("Rejected by anonymous.", { exact: true })).toBeVisible();
  await expect(page.getByText("Ran create_alert")).toHaveCount(0);
  await expect(page.locator(".change.rejected")).toContainText("rejected by the reviewer, not made");
});

test("alerts move between open, acknowledged and resolved", async ({ page }) => {
  await page.goto("/ui/it-ops/alerts");
  const rule = page.getByRole("listitem").filter({ hasText: "Rule high-severity-incident" });
  await expect(rule).toHaveCount(1);
  await rule.getByRole("button", { name: "Acknowledge" }).click();
  await expect(rule).toHaveCount(0);
  await page.getByRole("tab", { name: /Acknowledged/ }).click();
  await rule.getByRole("button", { name: "Resolve" }).click();
  await page.getByRole("tab", { name: /Resolved/ }).click();
  await expect(rule.getByRole("button", { name: "Reopen" })).toBeVisible();
});

test("a viewer signs in with a token and cannot approve", async ({ page }) => {
  await startTask(page);
  await page.evaluate(() => sessionStorage.setItem("sentinel.token", "revoked-token"));
  await page.reload();
  await expect(page.getByText("Your session ended or the token was revoked.")).toBeVisible();

  await page.getByLabel("Access token").fill("not-a-token");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toHaveText("This token is not valid.");

  await page.getByLabel("Access token").fill("e2e-viewer-token");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("e2e-viewer, viewer")).toBeVisible();
  const approval = page.getByRole("region", { name: "The agent wants to run create_alert" });
  await expect(approval.getByText("with the viewer role, which cannot approve actions")).toBeVisible();
  await expect(approval.getByRole("button", { name: "Approve and run" })).toHaveCount(0);
  await expect(page.getByText("Starting a task needs the operator role")).toBeVisible();
  await expect(page.getByRole("button", { name: "Start task" })).toHaveCount(0);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(approval.getByRole("button", { name: "Approve and run" })).toBeVisible();
});

test("pages load without console errors, including CSP violations", async ({ page }) => {
  const errors: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "error") errors.push(message.text());
  });
  for (const section of ["ask", "documents", "agent", "alerts", "insights"]) {
    await page.goto(`/ui/it-ops/${section}`);
    await page.waitForLoadState("networkidle");
  }
  expect(errors).toEqual([]);
});

test("insights count the runs and decisions made so far", async ({ page }) => {
  const approval = await startTask(page);
  await approval.getByRole("button", { name: "Approve and run" }).click();
  await expect(page.locator(".run-header .status")).toHaveText("Completed");

  await page.getByRole("link", { name: "Insights" }).click();
  const tile = (label: string) => page.locator(".tile").filter({ hasText: label });
  await expect(tile("Runs completed")).toContainText(/\d+ of \d+ finished runs/);
  await expect(tile("Actions approved")).toContainText(/[1-9]\d* approved/);
  await expect(page.getByRole("heading", { name: "Agent runs per day" })).toBeVisible();
  await page.getByText("Show the numbers").click();
  await expect(page.getByRole("table").getByRole("row")).toHaveCount(2);

  await page.getByRole("button", { name: "30 days" }).click();
  await expect(page.getByRole("button", { name: "30 days" })).toHaveAttribute("aria-pressed", "true");
});

import { expect, test } from "@playwright/test";

test("test conversations display privately per workspace and exclude live totals (mocked API)", async ({
	page,
}) => {
	const tokens: Record<string, string> = {
		"code-a-for-business-a-32-chars!!": "business-a",
		"code-b-for-business-b-32-chars!!": "business-b",
	};
	const records: Record<string, object> = {
		"business-a": {
			workspace: "business-a",
			live_totals: {
				total_sessions: 2,
				total_duration_ms: 45000,
				answered_sessions: 2,
				failed_sessions: 0,
			},
			test_sessions: [
				{
					id: "sess-a1",
					workspace: "business-a",
					mode: "test",
					reason: "hangup",
					outcome: "answered",
					duration_ms: 2400,
					assistant_version: 1,
					ended_at: 1765800000,
				},
			],
		},
		"business-b": {
			workspace: "business-b",
			live_totals: {
				total_sessions: 0,
				total_duration_ms: 0,
				answered_sessions: 0,
				failed_sessions: 0,
			},
			test_sessions: [
				{
					id: "sess-b1",
					workspace: "business-b",
					mode: "test",
					reason: "silence",
					outcome: "no_speech",
					duration_ms: 1100,
					assistant_version: 1,
					ended_at: 1765800100,
				},
			],
		},
	};
	await page.route("**/api/health", (route) =>
		route.fulfill({ status: 204, headers: { "X-Voice-Access-Mode": "demo" } }),
	);
	await page.route("**/workspaces/*/sessions", async (route) => {
		const url = new URL(route.request().url());
		const workspace = url.pathname.split("/")[2] ?? "";
		const auth = route.request().headers().authorization ?? "";
		const token = auth.replace(/^Bearer\s+/i, "");
		const authorized = tokens[token];
		if (!authorized) {
			await route.fulfill({ status: 401 });
			return;
		}
		if (authorized !== workspace) {
			await route.fulfill({ status: 403 });
			return;
		}
		await route.fulfill({
			status: 200,
			contentType: "application/json",
			body: JSON.stringify(records[workspace]),
		});
	});

	await page.setViewportSize({ width: 390, height: 850 });
	await page.goto("/");
	const workspace = page.getByLabel("Workspace");
	const access = page.getByLabel("Local access code");

	await workspace.selectOption("business-a");
	await access.fill("code-a-for-business-a-32-chars!!");
	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await expect(page.getByRole("region", { name: "Live totals" })).toContainText(
		"2 live sessions · 45.0 s · 2 answered · 0 failed",
	);
	const listA = page.getByRole("region", { name: "Test sessions" });
	await expect(listA).toContainText("2.4 s · hangup · answered");
	await expect(listA).not.toContainText("silence");

	await workspace.selectOption("business-b");
	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await expect(
		page.getByText("Access denied for this workspace."),
	).toBeVisible();

	await access.fill("code-b-for-business-b-32-chars!!");
	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await expect(page.getByRole("region", { name: "Live totals" })).toContainText(
		"0 live sessions",
	);
	const listB = page.getByRole("region", { name: "Test sessions" });
	await expect(listB).toContainText("1.1 s · silence · no_speech");
	await expect(listB).not.toContainText("2.4 s");
	expect(
		await page.evaluate(() => document.documentElement.scrollWidth),
	).toBeLessThanOrEqual(390);
});

test("test conversations reject wrong workspace on local API", async ({
	page,
}) => {
	const codeA = process.env.R7_TEST_CODE_A;
	const codeB = process.env.R7_TEST_CODE_B;
	test.setTimeout(60000);
	test.skip(!codeA || !codeB, "Requires two configured local workspaces");
	await page.setViewportSize({ width: 390, height: 850 });
	await page.goto("/");
	const workspace = page.getByLabel("Workspace");
	const access = page.getByLabel("Local access code");

	await workspace.selectOption("business-a");
	await access.fill(codeA ?? "");
	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await expect(page.getByRole("region", { name: "Live totals" })).toBeVisible();

	await workspace.selectOption("business-b");
	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await expect(
		page.getByText("Access denied for this workspace."),
	).toBeVisible();

	await access.fill(codeB ?? "");
	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await expect(page.getByRole("region", { name: "Live totals" })).toContainText(
		"0 live sessions",
	);
});

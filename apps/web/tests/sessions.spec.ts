import { readFile } from "node:fs/promises";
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
				{
					id: "sess-a2",
					workspace: "business-a",
					mode: "test",
					reason: "provider_failure",
					outcome: "failed",
					duration_ms: 5100,
					assistant_version: 2,
					ended_at: 1765790000,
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
	let revoked = false;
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
		if (revoked || authorized !== workspace) {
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
	await expect(listA).toContainText("2.4 s · Call ended · Answered");
	await expect(listA).not.toContainText("Idle timeout");
	await page.getByLabel("Sort calls").selectOption("longest");
	await expect(listA.locator(".session-item").first()).toContainText("5.1 s");
	await page.getByLabel("Outcome").selectOption("failed");
	await expect(listA.locator(".session-item")).toHaveCount(1);
	const downloadPromise = page.waitForEvent("download");
	await page.getByRole("button", { name: "Export CSV" }).click();
	const file = await (await downloadPromise).path();
	const csv = await readFile(file, "utf8");
	expect(csv).toContain(
		"ended_at_utc,duration_ms,reason,outcome,assistant_version",
	);
	expect(csv).toContain('"5100","provider_failure","failed"');
	expect(csv).not.toContain("2400");
	expect(csv).not.toContain("code-a-for-business-a");

	revoked = true;
	await page.getByRole("button", { name: "Refresh records" }).click();
	await expect(
		page.getByText("Access denied for this workspace."),
	).toBeVisible();
	await expect(listA).toHaveCount(0);
	await expect(page.getByRole("region", { name: "Live totals" })).toHaveCount(
		0,
	);
	await expect(page.getByRole("button", { name: "Export CSV" })).toHaveCount(0);
	revoked = false;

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
	await expect(listB).toContainText("1.1 s · Idle timeout · No speech");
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

test("each test call has one private final record and leaves live totals unchanged", async ({
	page,
}) => {
	const a = process.env.R7_TEST_CODE_A;
	const b = process.env.R7_TEST_CODE_B;
	test.skip(
		!a || !b || process.env.R7_DISPOSABLE_DB !== "1",
		"Requires a fresh disposable API database and local signing keys",
	);
	await page.goto("/");
	for (const [workspace, code, duration, label] of [
		["business-a", a, 2400, "2.4 s · Call ended · Answered"],
		["business-b", b, 1100, "1.1 s · Idle timeout · No speech"],
	] as const) {
		const headers = { Authorization: `Bearer ${code}` };
		const path = `/workspaces/${workspace}`;
		const grant = await page.request.post(`${path}/room-grants`, { headers });
		expect(grant.status()).toBe(200);
		const { session_id } = await grant.json();
		const end = `${path}/sessions/${session_id}/end`;
		const first = await page.request.post(end, {
			headers,
			data: {
				reason: workspace === "business-a" ? "hangup" : "silence",
				outcome: workspace === "business-a" ? "answered" : "no_speech",
				duration_ms: duration,
			},
		});
		expect(first.status()).toBe(200);
		const retry = await page.request.post(end, {
			headers,
			data: { reason: "error", outcome: "failed", duration_ms: 9999 },
		});
		expect(retry.status()).toBe(200);
		expect(await retry.json()).toEqual(await first.json());
		await page.getByLabel("Workspace").selectOption(workspace);
		await page.getByLabel("Local access code").fill(code ?? "");
		await page.getByText("Test conversations").click();
		await page.getByRole("button", { name: "Load records" }).click();
		const rows = page.locator(".session-item");
		await expect(rows).toHaveCount(1);
		await expect(rows).toContainText(label);
		await expect(
			page.getByRole("region", { name: "Live totals" }),
		).toContainText("0 live sessions · 0 ms · 0 answered · 0 failed");
	}
});

test("a mixed workspace response cannot be viewed or exported", async ({
	page,
}) => {
	await page.route("**/api/health", (route) =>
		route.fulfill({ status: 204, headers: { "X-Voice-Access-Mode": "demo" } }),
	);
	await page.route("**/workspaces/business-a/sessions", (route) =>
		route.fulfill({
			json: {
				workspace: "business-a",
				live_totals: {
					total_sessions: 0,
					total_duration_ms: 0,
					answered_sessions: 0,
					failed_sessions: 0,
				},
				test_sessions: [
					{
						id: "other",
						workspace: "business-b",
						mode: "test",
						reason: "hangup",
						outcome: "answered",
						duration_ms: 1200,
						assistant_version: 1,
						ended_at: 1765800100,
					},
				],
			},
		}),
	);
	await page.goto("/");
	await page.getByLabel("Workspace").selectOption("business-a");
	await page.getByLabel("Local access code").fill("mock-owner");
	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await expect(
		page.getByText("Session records unavailable for this workspace."),
	).toBeVisible();
	await expect(page.locator(".session-item")).toHaveCount(0);
	await expect(page.getByRole("button", { name: "Export CSV" })).toHaveCount(0);
});

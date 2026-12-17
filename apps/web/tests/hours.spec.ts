import { expect, test } from "@playwright/test";

type StoredDay = { opens: string; closes: string } | null;
type StoredHours = {
	workspace: string;
	version: number;
	days: Record<string, StoredDay>;
};

test("two workspaces save separate hours and reject cross-workspace access (mocked API)", async ({
	page,
}) => {
	const tokens: Record<string, string> = {
		"code-a-for-business-a-32-chars!!": "business-a",
		"code-b-for-business-b-32-chars!!": "business-b",
	};
	const store: Record<string, StoredHours> = {
		"business-a": { workspace: "business-a", version: 0, days: {} },
		"business-b": { workspace: "business-b", version: 0, days: {} },
	};
	await page.route("**/api/health", (route) =>
		route.fulfill({ status: 204, headers: { "X-Voice-Access-Mode": "demo" } }),
	);
	await page.route("**/workspaces/*/hours", async (route) => {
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
		if (route.request().method() === "GET") {
			await route.fulfill({
				status: 200,
				contentType: "application/json",
				body: JSON.stringify(store[workspace]),
			});
			return;
		}
		const body = route.request().postDataJSON() as {
			days: Record<string, StoredDay>;
		};
		store[workspace] = {
			workspace,
			version: store[workspace].version + 1,
			days: body.days,
		};
		await route.fulfill({
			status: 200,
			contentType: "application/json",
			body: JSON.stringify(store[workspace]),
		});
	});

	await page.setViewportSize({ width: 390, height: 850 });
	await page.goto("/");
	const workspace = page.getByLabel("Workspace");
	const access = page.getByLabel("Local access code");

	await workspace.selectOption("business-a");
	await access.fill("code-a-for-business-a-32-chars!!");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await page.getByLabel("Sunday status").selectOption("closed");
	await page.getByRole("button", { name: "Save hours" }).click();
	await expect(page.getByText("Hours saved for new sessions.")).toBeVisible();

	await workspace.selectOption("business-b");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await expect(
		page.getByText("Access denied for this workspace."),
	).toBeVisible();

	await access.fill("code-b-for-business-b-32-chars!!");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await page.getByLabel("Sunday status").selectOption("open");
	await page.getByLabel("Sunday opens").fill("11:00");
	await page.getByLabel("Sunday closes").fill("16:00");
	await page.getByRole("button", { name: "Save hours" }).click();
	await expect(page.getByText("Hours saved for new sessions.")).toBeVisible();

	await workspace.selectOption("business-a");
	await access.fill("code-a-for-business-a-32-chars!!");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await expect(page.getByLabel("Sunday status")).toHaveValue("closed");
	expect(
		await page.evaluate(() => document.documentElement.scrollWidth),
	).toBeLessThanOrEqual(390);
});

test("two businesses persist separate hours and reject cross-workspace access", async ({
	page,
}) => {
	const codeA = process.env.R6_TEST_CODE_A;
	const codeB = process.env.R6_TEST_CODE_B;
	test.setTimeout(60000);
	test.skip(!codeA || !codeB, "Requires two configured local workspaces");
	await page.setViewportSize({ width: 390, height: 850 });
	await page.goto("/");
	const workspace = page.getByLabel("Workspace");
	const access = page.getByLabel("Local access code");

	await workspace.selectOption("business-a");
	await access.fill(codeA ?? "");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await page.getByLabel("Saturday status").selectOption("open");
	await page.getByLabel("Saturday opens").fill("09:00");
	await page.getByLabel("Saturday closes").fill("17:30");
	await page.getByLabel("Sunday status").selectOption("closed");
	await page.getByRole("button", { name: "Save hours" }).click();
	await expect(page.getByText("Hours saved for new sessions.")).toBeVisible();

	await workspace.selectOption("business-b");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await expect(
		page.getByText("Access denied for this workspace."),
	).toBeVisible();

	await access.fill(codeB ?? "");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await page.getByLabel("Saturday status").selectOption("open");
	await page.getByLabel("Saturday opens").fill("09:00");
	await page.getByLabel("Saturday closes").fill("17:30");
	await page.getByLabel("Sunday status").selectOption("open");
	await page.getByLabel("Sunday opens").fill("11:00");
	await page.getByLabel("Sunday closes").fill("16:00");
	await page.getByRole("button", { name: "Save hours" }).click();
	await expect(page.getByText("Hours saved for new sessions.")).toBeVisible();

	await page.reload();
	await workspace.selectOption("business-a");
	await access.fill(codeA ?? "");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await expect(page.getByLabel("Sunday status")).toHaveValue("closed");

	const preview = page.getByRole("button", { name: "Preview answer" });
	const closed = page.getByText("We are closed on Sunday.");
	await preview.click();
	await expect(closed).toBeVisible();

	await workspace.selectOption("business-b");
	await expect(closed).toHaveCount(0);
	await access.fill(codeB ?? "");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await expect(page.getByLabel("Sunday status")).toHaveValue("open");
	await expect(page.getByLabel("Sunday opens")).toHaveValue("11:00");
	await expect(page.getByLabel("Sunday closes")).toHaveValue("16:00");
	await page.getByLabel("Sunday status").selectOption("closed");
	await preview.click();
	await expect(
		page.getByText("We are open on Sunday from 11 am to 4 pm."),
	).toBeVisible();
	await page.getByRole("button", { name: "Discard edits" }).click();
	await expect(page.getByLabel("Sunday status")).toHaveValue("open");
	// Another editor saves while this page still has the original schedule.
	const newHours = await page.request.put("/workspaces/business-b/hours", {
		headers: { Authorization: `Bearer ${codeB}` },
		data: { days: { sunday: { opens: "12:00", closes: "18:00" } } },
	});
	expect(newHours.ok()).toBe(true);
	await page.getByLabel("Sunday opens").fill("10:00");
	const save = page.getByRole("button", { name: "Save hours" });
	await save.click();
	await expect(page.locator("#pilot-hours").getByRole("alert")).toContainText(
		"changed elsewhere",
	);
	await expect(page.getByLabel("Sunday opens")).toHaveValue("10:00");
	await expect(save).toBeDisabled();
	await page.getByRole("button", { name: "Reload latest hours" }).click();
	await expect(page.getByLabel("Sunday opens")).toHaveValue("12:00");
	await expect(page.getByLabel("Sunday closes")).toHaveValue("18:00");
	await preview.click();
	const latest = page.getByText("We are open on Sunday from 12 pm to 6 pm.");
	await expect(latest).toBeVisible();
	await page.route("**/hours/preview", (route) => route.abort());
	await preview.click();
	await expect(page.getByText(/Request failed/)).toBeVisible();
	await expect(latest).toHaveCount(0);
	expect(
		await page.evaluate(() => document.documentElement.scrollWidth),
	).toBeLessThanOrEqual(390);
});

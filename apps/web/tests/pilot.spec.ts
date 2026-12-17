import { expect, test } from "@playwright/test";

test("owner and caller have separate permissions through the running web app", async ({
	browser,
	page,
	baseURL,
}) => {
	const password = process.env.PILOT_TEST_PASSWORD;
	test.skip(!password || !baseURL, "Requires the private pilot fixture");
	const origin = baseURL ?? "";
	const headers = { Origin: origin };
	await page.setViewportSize({ width: 390, height: 850 });
	const loginPage = await page.goto("/");
	expect(loginPage?.headers()["referrer-policy"]).toBe("no-referrer");
	expect(loginPage?.headers()["x-frame-options"]).toBe("DENY");
	await expect(
		page.getByRole("heading", { name: "Owner sign-in" }),
	).toBeVisible();
	await expect(page.getByLabel("Workspace")).toHaveCount(0);
	await page.getByLabel("Username").fill("owner-a");
	await page.getByLabel("Password").fill(password ?? "");
	await page.getByRole("button", { name: "Sign in" }).click();
	await expect(
		page.getByRole("heading", { name: "Business dashboard" }),
	).toBeVisible();
	await expect(page.getByLabel("Workspace").locator("option")).toHaveText([
		"business-a",
	]);
	await expect(page.getByLabel("Local access code")).toHaveCount(0);
	for (const width of [320, 390, 1440]) {
		await page.setViewportSize({ width, height: 900 });
		expect(
			await page.evaluate(() => document.documentElement.scrollWidth),
		).toBeLessThanOrEqual(width);
	}
	const saved = await page.request.put("/workspaces/business-a/hours", {
		headers,
		data: { days: { sunday: { opens: "11:00", closes: "16:30" } } },
	});
	expect(saved.status()).toBe(200);
	const preview = await page.request.post(
		"/workspaces/business-a/hours/preview",
		{
			headers,
			data: { day: "sunday" },
		},
	);
	expect(preview.status()).toBe(200);
	expect(await preview.json()).toMatchObject({
		status: "open",
		answer: "We are open on Sunday from 11 am to 4:30 pm.",
	});
	await page.getByRole("button", { name: "Try without a microphone" }).click();
	await page.getByLabel("Preview day").selectOption("sunday");
	await page.getByRole("button", { name: "Preview answer" }).click();
	await expect(
		page.getByText("We are open on Sunday from 11 am to 4:30 pm."),
	).toBeVisible();
	if (process.env.PILOT_TEST_SCREENSHOTS === "1") {
		await page.evaluate(() => window.scrollTo(0, 0));
		await page.screenshot({
			path: "test-results/release-owner-desktop.png",
			fullPage: true,
		});
		await page.setViewportSize({ width: 390, height: 850 });
		await page.screenshot({
			path: "test-results/release-owner-mobile.png",
			fullPage: true,
		});
	}
	const cookies = await page.context().cookies();
	expect(
		cookies.some(
			(cookie) =>
				cookie.httpOnly && cookie.sameSite === "Strict" && cookie.path === "/",
		),
	).toBe(true);

	await expect(
		(await page.request.get("/workspaces/business-a/hours")).status(),
	).toBe(200);
	await expect(
		(await page.request.get("/workspaces/business-b/hours")).status(),
	).toBe(403);
	const denied = await page.request.post("/workspaces/business-b/caller-link", {
		headers,
	});
	expect(denied.status()).toBe(403);
	await page.getByRole("button", { name: "Create new caller link" }).click();
	const field = page.getByRole("textbox", { name: "Caller link" });
	await expect(field).toBeVisible();
	const url = new URL(await field.inputValue());
	expect(url.pathname).toBe("/call");
	expect(url.search).toBe("");

	const caller = await browser.newContext({
		baseURL: origin,
		viewport: { width: 390, height: 850 },
	});
	try {
		const callPage = await caller.newPage();
		let grantRequests = 0;
		callPage.on("request", (request) => {
			if (new URL(request.url()).pathname === "/caller/room-grants")
				grantRequests++;
		});
		await callPage.routeWebSocket("wss://audio.pilot.invalid/**", () => {});
		await callPage.goto(url.href);
		await expect(callPage).toHaveURL("/call");
		await expect(
			callPage.getByRole("heading", { name: "Talk to the assistant" }),
		).toBeVisible();
		await expect(callPage.getByText("Assistant settings")).toHaveCount(0);
		await expect(callPage.getByLabel("Workspace")).toHaveCount(0);
		if (process.env.PILOT_TEST_SCREENSHOTS === "1")
			await callPage.screenshot({
				path: "test-results/release-caller-mobile.png",
				fullPage: true,
			});
		expect(
			await callPage.evaluate(() => document.documentElement.scrollWidth),
		).toBeLessThanOrEqual(390);
		await expect(
			callPage.getByRole("button", { name: "Create new caller link" }),
		).toHaveCount(0);
		expect(grantRequests).toBe(0);
		expect(
			(await caller.request.get("/workspaces/business-a/hours")).status(),
		).toBe(401);
		expect(
			(await caller.request.get("/workspaces/business-a/sessions")).status(),
		).toBe(401);
		const grant = callPage.waitForResponse(
			(response) => new URL(response.url()).pathname === "/caller/room-grants",
		);
		await callPage.getByRole("button", { name: "Start" }).click();
		expect((await grant).status()).toBe(200);
		expect(grantRequests).toBe(1);
		await callPage.getByRole("button", { name: "Stop" }).click();
		await expect(callPage.getByRole("button", { name: "Start" })).toBeEnabled();

		await page.getByRole("button", { name: "Create new caller link" }).click();
		await expect(field).toBeVisible();
		expect(await field.inputValue()).not.toBe(url.href);
		const rotated = await caller.request.post("/caller/room-grants", {
			data: { token: url.hash.slice(1) },
			headers,
		});
		expect(rotated.status()).toBe(401);
	} finally {
		await caller.close();
	}

	await page.getByRole("button", { name: "Sign out" }).click();
	await expect(
		page.getByRole("heading", { name: "Owner sign-in" }),
	).toBeVisible();
	await page.reload();
	await expect(
		page.getByRole("heading", { name: "Owner sign-in" }),
	).toBeVisible();
	expect((await page.request.get("/auth/me")).status()).toBe(401);
});

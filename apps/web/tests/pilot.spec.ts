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
	await page.goto("/");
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

	const caller = await browser.newContext({ baseURL: origin });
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

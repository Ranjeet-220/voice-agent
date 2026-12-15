import { expect, test } from "@playwright/test";

test("authorized settings persist and a scripted reply streams", async ({
	page,
}) => {
	test.setTimeout(60000);
	const code = process.env.R3_TEST_CODE;
	test.skip(!code, "Requires disposable assistant database");
	await page.setViewportSize({ width: 390, height: 850 });
	await page.goto("/");
	const access = page.getByLabel("Local access code");
	async function load(value: string) {
		await access.fill(value);
		await page.getByText("Assistant settings").click();
		await page.getByText("Load settings").click();
	}
	await load("wrong");
	await expect(page.getByText("Check your local access code.")).toBeVisible();
	await load(code ?? "");
	const greeting = page.getByLabel("Greeting");
	// A second run against the same disposable DB must still make a real edit.
	const previous = await greeting.inputValue();
	const welcome =
		previous === "Welcome to the demo!"
			? "Welcome back!"
			: "Welcome to the demo!";
	await greeting.fill(welcome);
	await page.getByLabel("Instructions").fill("Be brief.");
	await page.getByText("Save changes").click();
	await expect(page.getByText("Saved for new sessions.")).toBeVisible();
	await page.reload();
	await load(code ?? "");
	await expect(greeting).toHaveValue(welcome);
	await expect(page.getByLabel("Instructions")).toHaveValue("Be brief.");
	// Record intermediate DOM states even when the test runner polls slowly.
	await page.evaluate(() => {
		const observer = new MutationObserver(() => {
			const text = document.querySelector(
				'[aria-label="Scripted preview"] p',
			)?.textContent;
			if (text && !text.includes("Which location")) {
				document.documentElement.dataset.partialPreview = text;
				observer.disconnect();
			}
		});
		observer.observe(document.body, {
			childList: true,
			subtree: true,
			characterData: true,
		});
	});
	await page.getByText("Preview reply").click();
	const preview = page.getByRole("region", { name: "Scripted preview" });
	await expect(preview).toContainText(welcome);
	await expect(preview).toContainText("Which location do you mean?");
	expect(
		await page.locator("html").getAttribute("data-partial-preview"),
	).toContain(welcome);
	expect(
		await page.evaluate(() => document.documentElement.scrollWidth),
	).toBeLessThanOrEqual(390);
	await access.clear();
	await expect(greeting).toHaveCount(0);
	await expect(preview).toHaveCount(0);
});

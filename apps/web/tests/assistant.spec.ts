import { expect, test } from "@playwright/test";

test("authorized settings persist and a scripted reply streams", async ({
	page,
}) => {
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
	await greeting.fill("Welcome to the demo!");
	await page.getByLabel("Instructions").fill("Be brief.");
	await page.getByText("Save changes").click();
	await expect(page.getByText("Saved for new sessions.")).toBeVisible();
	await page.reload();
	await load(code ?? "");
	await expect(greeting).toHaveValue("Welcome to the demo!");
	await expect(page.getByLabel("Instructions")).toHaveValue("Be brief.");
	await page.getByText("Preview reply").click();
	const preview = page.getByRole("region", { name: "Scripted preview" });
	await expect(preview).toContainText("Welcome to the demo!");
	await expect(preview).not.toContainText("Which location");
	await expect(preview).toContainText("Which location do you mean?");
	expect(
		await page.evaluate(() => document.documentElement.scrollWidth),
	).toBeLessThanOrEqual(390);
	await access.clear();
	await expect(greeting).toHaveCount(0);
	await expect(preview).toHaveCount(0);
});

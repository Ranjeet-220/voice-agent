import { expect, test } from "@playwright/test";

for (const width of [390, 1280]) {
	test(`local connectivity at ${width}px`, async ({ page }) => {
		await page.setViewportSize({ width, height: 850 });
		await page.goto("/");
		const heading = page.getByRole("heading");
		const retry = page.getByRole("button", { name: "Check again" });
		if (process.env.EXPECT_OFFLINE === "1") {
			await expect(heading).toHaveText("API offline");
			await expect(page.getByText(/start the fastapi server/i)).toBeVisible();
		} else {
			await expect(heading).toHaveText("API connected");
			await page.route("**/api/health", (route) =>
				route.fulfill({ status: 503 }),
			);
			await retry.click();
			await expect(heading).toHaveText("API offline");
			await page.unroute("**/api/health");
			await retry.click();
			await expect(heading).toHaveText("API connected");
		}
		await expect(retry).toBeEnabled();
		expect(
			await page.evaluate(() => document.documentElement.scrollWidth),
		).toBeLessThanOrEqual(width);
		await page.screenshot({ path: `test-results/status-${width}.png` });
	});
}

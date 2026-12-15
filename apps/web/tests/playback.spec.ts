import { expect, test } from "@playwright/test";

test("two replies on one agent track play once and stop cleanly", async ({
	page,
}) => {
	const code = process.env.R4_TEST_CODE;
	test.skip(!code, "Requires local two-tone fixture");
	await page.addInitScript(() => {
		const play = HTMLMediaElement.prototype.play;
		const stats = { calls: 0, tones: [] as number[] };
		Object.assign(window, { playbackStats: stats });
		HTMLMediaElement.prototype.play = function () {
			if (this.matches(".audio-check audio")) stats.calls++;
			return play.call(this);
		};
		document.addEventListener(
			"playing",
			(event) => {
				const output = event.target;
				if (
					!(output instanceof HTMLAudioElement) ||
					!(output.srcObject instanceof MediaStream)
				)
					return;
				const context = new AudioContext();
				const meter = context.createAnalyser();
				context.createMediaStreamSource(output.srcObject).connect(meter);
				const bins = new Float32Array(meter.frequencyBinCount);
				let last = 0;
				const timer = setInterval(() => {
					if (!output.srcObject) {
						clearInterval(timer);
						void context.close();
						return;
					}
					meter.getFloatFrequencyData(bins);
					const peak = Math.max(...bins);
					const hz = (bins.indexOf(peak) * context.sampleRate) / meter.fftSize;
					const tone = [600, 1000].find((value) => Math.abs(value - hz) < 40);
					if (peak > -50 && tone && tone !== last) {
						stats.tones.push(tone);
						last = tone;
					}
				}, 30);
			},
			true,
		);
	});
	await page.goto("/");
	await page.getByLabel("Local access code").fill(code ?? "");
	await page.getByRole("button", { name: "Start" }).click();
	const state = page.locator(".voice-state");
	await expect(state).toHaveText("Listening");
	for (let i = 0; i < 2; i++) {
		await expect(state).toHaveText("Assistant speaking", { timeout: 9000 });
		await expect(state).toHaveText("Listening");
	}
	expect(
		await page.evaluate(() => Reflect.get(window, "playbackStats")),
	).toEqual({ calls: 1, tones: [600, 1000] });
	await page.getByRole("button", { name: "Stop" }).click();
	await expect(state).toHaveCount(0);
	await expect(page.locator("audio")).toHaveJSProperty("srcObject", null);
});

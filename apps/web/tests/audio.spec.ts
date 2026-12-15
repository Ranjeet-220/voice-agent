import { expect, test } from "@playwright/test";

test("authorized browser receives a 1 kHz tone and releases the microphone", async ({
	page,
}) => {
	test.setTimeout(60000);
	const code = process.env.DEMO_ACCESS_CODE;
	test.skip(!code, "Run with the local audio demo");
	await page.addInitScript(() => {
		const getMedia = navigator.mediaDevices.getUserMedia.bind(
			navigator.mediaDevices,
		);
		navigator.mediaDevices.getUserMedia = async (constraints) => {
			const stream = await getMedia(constraints);
			for (const track of stream.getAudioTracks()) {
				Object.assign(window, { testMic: track });
			}
			return stream;
		};
		document.addEventListener(
			"playing",
			(event) => {
				const player = event.target;
				if (
					!(player instanceof HTMLAudioElement) ||
					!(player.srcObject instanceof MediaStream)
				)
					return;
				const ctx = new AudioContext();
				const analyser = ctx.createAnalyser();
				ctx.createMediaStreamSource(player.srcObject).connect(analyser);
				const bins = new Float32Array(analyser.frequencyBinCount);
				const interval = setInterval(() => {
					analyser.getFloatFrequencyData(bins);
					const peak = Math.max(...bins);
					const hz = (bins.indexOf(peak) * ctx.sampleRate) / analyser.fftSize;
					if (peak > -55 && Math.abs(hz - 1000) < 40) {
						Object.assign(window, { toneDetected: true });
						clearInterval(interval);
						void ctx.close();
					}
				}, 20);
			},
			true,
		);
	});
	await page.goto("/");
	const input = page.getByLabel("Local access code");
	const start = page.getByRole("button", { name: "Start" });
	await input.fill("invalid");
	await start.click();
	await expect(page.getByText("Check your local access code.")).toBeVisible();
	await input.fill(code ?? "");
	await start.click();
	await expect(page.getByText(/Test tone received/)).toBeVisible({
		timeout: 26000,
	});
	await page.waitForFunction(() => Reflect.get(window, "toneDetected"), null, {
		timeout: 4000,
	});
	await page.getByRole("button", { name: "Stop" }).click();
	await expect(start).toBeEnabled();
	expect(
		await page.evaluate(() => Reflect.get(window, "testMic").readyState),
	).toBe("ended");
	expect(
		await page
			.locator("audio")
			.evaluate((el) => (el as HTMLAudioElement).srcObject === null),
	).toBe(true);
});

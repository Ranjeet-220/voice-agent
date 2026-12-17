import { expect, test } from "@playwright/test";

test("reset releases a late microphone grant and allows a new attempt", async ({
	page,
}) => {
	let grantCalls = 0;
	await page.route("**/api/health", (route) =>
		route.fulfill({ status: 204, headers: { "X-Voice-Access-Mode": "demo" } }),
	);
	await page.route("**/room-grants", async (route) => {
		grantCalls++;
		if (grantCalls === 1) {
			await route.fulfill({
				status: 200,
				contentType: "application/json",
				body: JSON.stringify({
					token: "not-a-livekit-token",
					server_url: "ws://127.0.0.1:7880",
					greeting: "Hello from session 1",
					version: 1,
				}),
			});
			return;
		}
		await route.fulfill({ status: 401 });
	});
	await page.addInitScript(() => {
		navigator.mediaDevices.getUserMedia = () =>
			new Promise<MediaStream>((resolve) => {
				Object.assign(window, {
					allowMic: () => {
						const context = new AudioContext();
						const stream = context.createMediaStreamDestination().stream;
						Object.assign(window, { testMic: stream.getAudioTracks()[0] });
						resolve(stream);
					},
				});
			});
	});
	await page.goto("/");
	await expect(page.getByRole("heading")).toHaveText("API connected");
	await page
		.getByLabel("Local access code")
		.fill("demo-code-placeholder-32-chars!!");
	const start = page.getByRole("button", { name: "Start" });
	await start.click();
	await page.waitForFunction(
		() => typeof Reflect.get(window, "allowMic") === "function",
	);
	await page.getByRole("button", { name: "Reset" }).click();
	await page.evaluate(() => Reflect.get(window, "allowMic")());
	await expect
		.poll(() => page.evaluate(() => Reflect.get(window, "testMic").readyState))
		.toBe("ended");
	await expect(
		page.getByText(/Conversation reset\.|Start to share your microphone/),
	).toBeVisible();
	await expect(start).toBeEnabled();
	await expect(
		page.getByRole("region", { name: "Demo transcript" }),
	).toHaveCount(0);
	await expect(
		page.getByRole("region", { name: "Assistant replies" }),
	).toHaveCount(0);
	if (await page.getByRole("button", { name: "Reset" }).isVisible()) {
		await page.getByRole("button", { name: "Reset" }).click();
		await expect(
			page.getByText(
				"Start to share your microphone. Wait for Listening before you speak.",
			),
		).toBeVisible();
	}
	await start.click();
	await expect(page.getByText("Check your local access code.")).toBeVisible();
	expect(grantCalls).toBe(2);
});

test("interruption stops stale playback and reset reconnects a clean session", async ({
	page,
}) => {
	const code = process.env.R5_TEST_CODE;
	test.setTimeout(90000);
	test.skip(!code, "Requires local interruption fixture");
	await page.addInitScript(() => {
		navigator.mediaDevices.getUserMedia = async () => {
			const context = new AudioContext();
			await context.resume();
			const stream = context.createMediaStreamDestination().stream;
			for (const track of stream.getAudioTracks()) {
				Object.assign(window, { testMic: track });
			}
			return stream;
		};
		const tones: number[] = [];
		const metered = new WeakSet<MediaStream>();
		Object.assign(window, { r5Tones: tones });
		document.addEventListener(
			"playing",
			(event) => {
				const output = event.target;
				if (
					!(output instanceof HTMLAudioElement) ||
					!(output.srcObject instanceof MediaStream) ||
					metered.has(output.srcObject)
				)
					return;
				const stream = output.srcObject;
				metered.add(stream);
				const context = new AudioContext();
				const meter = context.createAnalyser();
				context.createMediaStreamSource(stream).connect(meter);
				const bins = new Float32Array(meter.frequencyBinCount);
				let last = 0;
				const timer = setInterval(() => {
					if (output.srcObject !== stream) {
						clearInterval(timer);
						void context.close();
						return;
					}
					meter.getFloatFrequencyData(bins);
					const peak = Math.max(...bins);
					const hz = (bins.indexOf(peak) * context.sampleRate) / meter.fftSize;
					const tone = [600, 800, 1000].find(
						(value) => Math.abs(value - hz) < 40,
					);
					if (peak > -50 && tone && tone !== last) {
						tones.push(tone);
						last = tone;
					}
				}, 30);
			},
			true,
		);
	});
	await page.goto("/");
	await page.getByLabel("Local access code").fill(code ?? "");
	const start = page.getByRole("button", { name: "Start" });
	await start.click();
	const state = page.locator(".voice-state");
	await expect(state).toHaveText("Listening", { timeout: 15000 });
	await expect(state).toHaveText("Assistant speaking", { timeout: 9000 });
	await expect(state).toHaveText("Listening", { timeout: 9000 });
	await expect(
		page.getByRole("region", { name: "Assistant replies" }),
	).toContainText("We open at eleven on Sunday.", { timeout: 12000 });
	await expect(
		page.getByRole("region", { name: "Assistant replies" }),
	).not.toContainText("Stale Saturday retry.");
	await expect(state).toHaveText("Assistant speaking", { timeout: 9000 });
	await expect(state).toHaveText("Listening", { timeout: 9000 });
	expect(await page.evaluate(() => Reflect.get(window, "r5Tones"))).toEqual([
		600, 1000,
	]);
	await page.getByRole("button", { name: "Reset" }).click();
	await expect(state).toHaveCount(0);
	await expect(
		page.getByRole("region", { name: "Demo transcript" }),
	).toHaveCount(0);
	await expect(
		page.getByRole("region", { name: "Assistant replies" }),
	).toHaveCount(0);
	await expect(page.locator("audio")).toHaveJSProperty("srcObject", null);
	expect(
		await page.evaluate(() => Reflect.get(window, "testMic").readyState),
	).toBe("ended");
	await expect(start).toBeEnabled();
	// Interrupt the first attachment before play() resolves on reconnect.
	await page.evaluate(() => {
		const output = document.querySelector("audio");
		if (!output) throw new Error("Missing audio output");
		const play = output.play.bind(output);
		output.play = async () => {
			output.play = play;
			await play();
			if (output.paused) return;
			await new Promise<void>((resolve) =>
				output.addEventListener("pause", () => resolve(), { once: true }),
			);
		};
	});
	await start.click();
	await expect(state).toHaveText("Listening", { timeout: 15000 });
	await expect(
		page.getByRole("region", { name: "Assistant replies" }),
	).toContainText("Fresh session ready.", { timeout: 12000 });
	await expect(
		page.getByRole("region", { name: "Assistant replies" }),
	).not.toContainText("Sunday");
	await expect(
		page.getByRole("region", { name: "Assistant replies" }),
	).not.toContainText("Pre-reply cancelled text.");
	await expect(
		page.getByRole("region", { name: "Assistant replies" }),
	).not.toContainText("Second cancelled");
	await expect(state).toHaveText("Assistant speaking", { timeout: 9000 });
	await expect(state).toHaveText("Listening", { timeout: 9000 });
	expect(await page.evaluate(() => Reflect.get(window, "r5Tones"))).toEqual([
		600, 1000, 800,
	]);
	const [endRequest] = await Promise.all([
		page.waitForRequest(
			(req) => req.url().includes("/sessions/") && req.url().endsWith("/end"),
		),
		page.getByRole("button", { name: "Stop" }).click(),
	]);
	expect(endRequest.postDataJSON()).toMatchObject({
		reason: "hangup",
		outcome: "no_speech",
	});
	await expect(state).toHaveCount(0);
});

test("waits for microphone permission and uses the audio endpoint from the grant", async ({
	page,
}) => {
	let joined = 0;
	await page.clock.install();
	await page.routeWebSocket("wss://audio.pilot.invalid/**", () => joined++);
	await page.route("**/api/health", (route) =>
		route.fulfill({ status: 204, headers: { "X-Voice-Access-Mode": "demo" } }),
	);
	await page.route("**/room-grants", (route) =>
		route.fulfill({
			json: {
				token: "fixture-token",
				server_url: "wss://audio.pilot.invalid",
				greeting: "Hello",
				version: 1,
			},
		}),
	);
	await page.addInitScript(() => {
		navigator.mediaDevices.getUserMedia = async () =>
			new Promise<MediaStream>((resolve) => {
				Object.assign(window, {
					resolvePilotMic: () => {
						const context = new AudioContext();
						resolve(context.createMediaStreamDestination().stream);
					},
				});
			});
	});
	await page.goto("/");
	await page.getByLabel("Local access code").fill("fixture-code");
	await page.getByRole("button", { name: "Start" }).click();
	await expect(
		page.getByText("Allow microphone access to continue."),
	).toBeVisible();
	await page.clock.fastForward(30000);
	await expect(
		page.getByText("Allow microphone access to continue."),
	).toBeVisible();
	await page.evaluate(() => Reflect.get(window, "resolvePilotMic")());
	await expect.poll(() => joined).toBe(1);
	await page.getByRole("button", { name: "Reset" }).click();
});

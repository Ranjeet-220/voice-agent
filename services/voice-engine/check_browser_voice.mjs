import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";

const require = createRequire(
	path.resolve(process.cwd(), "apps/web/package.json"),
);
const { chromium } = require("playwright");

function assert(condition, message) {
	if (!condition) throw new Error(message);
}

async function waitFor(fn, timeoutMs, message) {
	const deadline = Date.now() + timeoutMs;
	while (Date.now() < deadline) {
		const value = await fn();
		if (value) return value;
		await new Promise((resolve) => setTimeout(resolve, 100));
	}
	throw new Error(`Timed out: ${message}`);
}

const code = process.env.DEMO_ACCESS_CODE;
const baseUrl = process.env.VOICE_WEB_URL || "http://127.0.0.1:41328";
const clip1Path = process.env.SPEECH_CLIP_1_PATH;
const clip2Path = process.env.SPEECH_CLIP_2_PATH;
assert(
	code && clip1Path && clip2Path,
	"Missing DEMO_ACCESS_CODE or speech clips",
);
const clip1 = readFileSync(clip1Path, "utf8").trim();
const clip2 = readFileSync(clip2Path, "utf8").trim();

const browser = await chromium.launch({
	channel: "chrome",
	args: [
		"--use-fake-device-for-media-stream",
		"--use-fake-ui-for-media-stream",
		"--mute-audio",
	],
});

const pageErrors = [];
const roomGrantPayloads = [];
try {
	const context = await browser.newContext({
		viewport: { width: 1280, height: 800 },
	});
	const page = await context.newPage();
	page.on("pageerror", (err) => pageErrors.push(err.message));
	page.on("response", async (res) => {
		if (res.url().endsWith("/room-grants")) {
			try {
				roomGrantPayloads.push(await res.text());
			} catch {
				// ignore aborted response
			}
		}
	});

	await page.addInitScript(
		({ c1, c2 }) => {
			function decodePcm(base64) {
				const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
				return new Int16Array(bytes.buffer);
			}
			const clips = [decodePcm(c1), decodePcm(c2)];
			let micCtx;
			let dest;
			navigator.mediaDevices.getUserMedia = async () => {
				micCtx = new AudioContext();
				await micCtx.resume();
				dest = micCtx.createMediaStreamDestination();
				for (const track of dest.stream.getAudioTracks()) {
					Object.assign(window, { testMic: track });
				}
				return dest.stream;
			};
			Object.assign(window, {
				detectedHz: [],
				resetDetectedHz() {
					window.detectedHz = [];
				},
				speak(index) {
					if (!micCtx || !dest) throw new Error("Mic not initialized");
					const data = clips[index];
					const buffer = micCtx.createBuffer(1, data.length, 16000);
					buffer.copyToChannel(
						Float32Array.from(data, (x) => x / 32768),
						0,
					);
					const src = micCtx.createBufferSource();
					src.buffer = buffer;
					src.connect(dest);
					src.start();
				},
			});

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
					analyser.fftSize = 2048;
					ctx.createMediaStreamSource(player.srcObject).connect(analyser);
					const bins = new Float32Array(analyser.frequencyBinCount);
					const timer = setInterval(() => {
						if (!player.srcObject) {
							clearInterval(timer);
							void ctx.close();
							return;
						}
						analyser.getFloatFrequencyData(bins);
						const peak = Math.max(...bins);
						if (peak > -50) {
							const hz =
								(bins.indexOf(peak) * ctx.sampleRate) / analyser.fftSize;
							window.detectedHz.push(Math.round(hz));
						}
					}, 30);
				},
				true,
			);
		},
		{ c1: clip1, c2: clip2 },
	);

	await page.goto(baseUrl);
	await page.getByText("API connected").waitFor({ timeout: 10000 });
	await page.getByLabel("Local access code").fill(code);

	// 1. Configure pinned assistant settings in the shared disposable DB.
	await page.getByText("Assistant settings").click();
	await page.getByRole("button", { name: "Load settings" }).click();
	await page.getByLabel("Greeting").fill("Pinned D8 greeting");
	await page
		.getByLabel("Instructions")
		.fill("Saturday 9 am to 5 pm. Closed on Sunday.");
	await page.getByRole("button", { name: "Save changes" }).click();
	await page.getByText("Saved for new sessions.").waitFor({ timeout: 10000 });

	// 2. Start voice session and verify pinned greeting + Turn 1 speech/audio/snapshots.
	await page.getByRole("button", { name: "Start" }).click();
	await page
		.getByText("Assistant audio connected.")
		.waitFor({ timeout: 15000 });
	await page.getByText("Listening").waitFor({ timeout: 5000 });

	const replyRegion = page.getByRole("region", { name: "Assistant replies" });
	const transcriptRegion = page.getByRole("region", {
		name: "Demo transcript",
	});
	await replyRegion.getByText("Pinned D8 greeting").waitFor({ timeout: 5000 });

	await page.evaluate(() => window.speak(0));
	await transcriptRegion
		.locator('[data-final="true"]', { hasText: "When do you open Saturday?" })
		.waitFor({ timeout: 12000 });
	await replyRegion
		.locator('[data-final="true"]', {
			hasText: "On Saturday, we open from 9 am to 5 pm.",
		})
		.waitFor({ timeout: 12000 });
	await page.getByText("Assistant speaking").waitFor({ timeout: 5000 });
	await waitFor(
		() =>
			page.evaluate(() =>
				window.detectedHz.some((hz) => Math.abs(hz - 600) < 40),
			),
		5000,
		"600 Hz Turn 1 playback",
	);

	// 3. Interrupt mid-playback with Turn 2 and verify stale 600 Hz stays stopped.
	await page.evaluate(() => {
		window.resetDetectedHz();
		window.speak(1);
	});
	await transcriptRegion
		.locator('[data-final="true"]', { hasText: "Actually, what about Sunday?" })
		.waitFor({ timeout: 12000 });
	await replyRegion
		.locator('[data-final="true"]', { hasText: "We're closed on Sunday." })
		.waitFor({ timeout: 12000 });
	await waitFor(
		() =>
			page.evaluate(() =>
				window.detectedHz.some((hz) => Math.abs(hz - 1000) < 40),
			),
		6000,
		"1000 Hz Turn 2 playback",
	);
	const postInterruptHz = await page.evaluate(() => window.detectedHz);
	const first1k = postInterruptHz.findIndex((hz) => Math.abs(hz - 1000) < 40);
	const staleAfter1k = postInterruptHz
		.slice(first1k)
		.some((hz) => Math.abs(hz - 600) < 40);
	assert(
		!staleAfter1k,
		`Found stale 600 Hz after Turn 2 started: ${postInterruptHz}`,
	);

	// 4. Stop clears UI and releases mic, then reconnect starts a clean session.
	await page.getByRole("button", { name: "Stop" }).click();
	await page.getByRole("button", { name: "Start" }).waitFor({ timeout: 5000 });
	assert(
		(await transcriptRegion.count()) === 0 && (await replyRegion.count()) === 0,
		"Panels did not clear on Stop",
	);
	assert(
		(await page.evaluate(() => window.testMic?.readyState)) === "ended",
		"Microphone track was not stopped",
	);

	// Update settings and reconnect to verify fresh session state & updated greeting.
	await page.getByLabel("Greeting").fill("Reconnected D8 greeting");
	await page
		.getByLabel("Instructions")
		.fill("Saturday 9 am to 5 pm. Open Sunday 11 am to 4 pm.");
	await page.getByRole("button", { name: "Save changes" }).click();
	await page.getByText("Saved for new sessions.").waitFor({ timeout: 10000 });

	await page.evaluate(() => window.resetDetectedHz());
	await page.getByRole("button", { name: "Start" }).click();
	await page
		.getByText("Assistant audio connected.")
		.waitFor({ timeout: 15000 });
	await replyRegion
		.getByText("Reconnected D8 greeting")
		.waitFor({ timeout: 5000 });
	assert(
		(await replyRegion.locator('[data-final="true"]').count()) === 0,
		"Reconnected session retained stale reply lines",
	);
	await page.evaluate(() => window.speak(0));
	await replyRegion
		.locator('[data-final="true"]', {
			hasText: "On Saturday, we open from 9 am to 5 pm.",
		})
		.waitFor({ timeout: 12000 });
	await page.evaluate(() => window.speak(1));
	await replyRegion
		.locator('[data-final="true"]', {
			hasText: "On Sunday, we open from 11 am to 4 pm.",
		})
		.waitFor({ timeout: 12000 });

	await page.getByRole("button", { name: "Stop" }).click();
	await page.getByRole("button", { name: "Start" }).waitFor({ timeout: 5000 });

	for (const payload of roomGrantPayloads) {
		assert(
			!payload.includes("Closed on Sunday") && !payload.includes("Open Sunday"),
			"Instructions leaked in room grant",
		);
	}
	assert(pageErrors.length === 0, `Page errors: ${pageErrors.join("; ")}`);
	console.log("Browser voice integration check passed");
} finally {
	await browser.close();
}

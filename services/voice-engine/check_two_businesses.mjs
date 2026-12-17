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

const codeA = process.env.TWO_BIZ_CODE_A;
const codeB = process.env.TWO_BIZ_CODE_B;
const baseUrl = process.env.VOICE_WEB_URL || "http://127.0.0.1:41329";
const clip1Path = process.env.SPEECH_CLIP_1_PATH;
const clip2Path = process.env.SPEECH_CLIP_2_PATH;
assert(
	codeA && codeB && clip1Path && clip2Path,
	"Missing two-business codes or speech clips",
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
try {
	const context = await browser.newContext({
		viewport: { width: 1280, height: 900 },
	});
	const page = await context.newPage();
	page.on("pageerror", (err) => pageErrors.push(err.message));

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
	const workspace = page.getByLabel("Workspace");
	const access = page.getByLabel("Local access code");

	// 1. Configure Business A via real Next.js -> FastAPI forwarding (Saturday 9-5:30, Sunday closed).
	await workspace.selectOption("business-a");
	await access.fill(codeA);
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await page.getByLabel("Saturday status").selectOption("open");
	await page.getByLabel("Saturday opens").fill("09:00");
	await page.getByLabel("Saturday closes").fill("17:30");
	await page.getByLabel("Sunday status").selectOption("closed");
	await page.getByRole("button", { name: "Save hours" }).click();
	await page
		.getByText("Hours saved for new sessions.")
		.waitFor({ timeout: 10000 });

	// 2. Verify Business B rejects Business A's code, then configure Business B (Sunday 11 am - 4 pm, twice for v2).
	await workspace.selectOption("business-b");
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await page
		.getByText("Access denied for this workspace.")
		.waitFor({ timeout: 10000 });

	await access.fill(codeB);
	await page.getByText("Business hours").click();
	await page.getByRole("button", { name: "Load hours" }).click();
	await page.getByLabel("Saturday status").selectOption("open");
	await page.getByLabel("Saturday opens").fill("09:00");
	await page.getByLabel("Saturday closes").fill("17:30");
	await page.getByLabel("Sunday status").selectOption("open");
	await page.getByLabel("Sunday opens").fill("11:00");
	await page.getByLabel("Sunday closes").fill("16:00");
	await page.getByRole("button", { name: "Save hours" }).click();
	await page
		.getByText("Hours saved for new sessions.")
		.waitFor({ timeout: 10000 });

	// 3. Call Business A: Saturday -> interrupt -> Sunday closed -> check private test record & unchanged live total.
	await workspace.selectOption("business-a");
	await access.fill(codeA);
	await page.evaluate(() => window.resetDetectedHz());
	await page.getByRole("button", { name: "Start" }).click();
	await page
		.getByText("Assistant audio connected.")
		.waitFor({ timeout: 15000 });

	const replyRegion = page.getByRole("region", { name: "Assistant replies" });
	const transcriptRegion = page.getByRole("region", {
		name: "Demo transcript",
	});
	await page.evaluate(() => window.speak(0));
	await transcriptRegion
		.locator('[data-final="true"]', { hasText: "When do you open Saturday?" })
		.waitFor({ timeout: 12000 });
	await replyRegion
		.locator('[data-final="true"]', {
			hasText: "On Saturday, we're open from 9 am to 5:30 pm.",
		})
		.waitFor({ timeout: 12000 });
	await waitFor(
		() =>
			page.evaluate(() =>
				window.detectedHz.some((hz) => Math.abs(hz - 600) < 40),
			),
		5000,
		"Business A 600 Hz playback",
	);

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
		"Business A 1000 Hz playback",
	);
	// Collect samples through the entire corrected tone before checking for stale audio.
	await new Promise((resolve) => setTimeout(resolve, 1400));
	const postHzA = await page.evaluate(() => window.detectedHz);
	const first1kA = postHzA.findIndex((hz) => Math.abs(hz - 1000) < 40);
	assert(
		!postHzA.slice(first1kA).some((hz) => Math.abs(hz - 600) < 40),
		`Business A resumed stale 600 Hz: ${postHzA}`,
	);

	await page.getByRole("button", { name: "Stop" }).click();
	await page.getByRole("button", { name: "Start" }).waitFor({ timeout: 5000 });
	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await page
		.getByRole("region", { name: "Live totals" })
		.getByText("1 live sessions · 12.5 s · 1 answered · 0 failed")
		.waitFor({ timeout: 10000 });
	await page
		.getByRole("region", { name: "Test sessions" })
		.getByText(/Call ended · Answered/)
		.waitFor({ timeout: 10000 });

	// 4. Call Business B: Saturday -> interrupt -> Sunday 11 am to 4 pm -> Reset -> isolated records.
	await workspace.selectOption("business-b");
	await access.fill(codeB);
	await page.evaluate(() => window.resetDetectedHz());
	await page.getByRole("button", { name: "Start" }).click();
	await page
		.getByText("Assistant audio connected.")
		.waitFor({ timeout: 15000 });

	await page.evaluate(() => window.speak(0));
	await replyRegion
		.locator('[data-final="true"]', {
			hasText: "On Saturday, we're open from 9 am to 5:30 pm.",
		})
		.waitFor({ timeout: 12000 });
	await waitFor(
		() =>
			page.evaluate(() =>
				window.detectedHz.some((hz) => Math.abs(hz - 600) < 40),
			),
		5000,
		"Business B 600 Hz playback",
	);

	await page.evaluate(() => {
		window.resetDetectedHz();
		window.speak(1);
	});
	await replyRegion
		.locator('[data-final="true"]', {
			hasText: "On Sunday, we're open from 11 am to 4 pm.",
		})
		.waitFor({ timeout: 12000 });
	await waitFor(
		() =>
			page.evaluate(() =>
				window.detectedHz.some((hz) => Math.abs(hz - 1000) < 40),
			),
		6000,
		"Business B 1000 Hz playback",
	);
	await new Promise((resolve) => setTimeout(resolve, 1400));
	const postHzB = await page.evaluate(() => window.detectedHz);
	const first1kB = postHzB.findIndex((hz) => Math.abs(hz - 1000) < 40);
	assert(
		!postHzB.slice(first1kB).some((hz) => Math.abs(hz - 600) < 40),
		`Business B resumed stale 600 Hz: ${postHzB}`,
	);

	await page.getByRole("button", { name: "Reset" }).click();
	await page.getByRole("button", { name: "Start" }).waitFor({ timeout: 5000 });
	assert(
		(await transcriptRegion.count()) === 0 && (await replyRegion.count()) === 0,
		"Panels did not clear on Reset",
	);
	assert(
		(await page.evaluate(() => window.testMic?.readyState)) === "ended",
		"Microphone track did not end on Reset",
	);

	await page.getByText("Test conversations").click();
	await page.getByRole("button", { name: "Load records" }).click();
	await page
		.getByRole("region", { name: "Live totals" })
		.getByText("0 live sessions · 0 ms · 0 answered · 0 failed")
		.waitFor({ timeout: 10000 });
	await page
		.getByRole("region", { name: "Test sessions" })
		.getByText(/Test records \(1\)/)
		.waitFor({ timeout: 10000 });
	await page
		.getByRole("region", { name: "Test sessions" })
		.getByText(/Call ended · Answered/)
		.waitFor({ timeout: 10000 });

	assert(pageErrors.length === 0, `Page errors: ${pageErrors.join("; ")}`);
	console.log("Two-business browser voice integration check passed");
} finally {
	await browser.close();
}

import { execFileSync } from "node:child_process";
import { expect, test } from "@playwright/test";
import {
	decodeCaption,
	decodeControl,
	decodeControlEvent,
	updateCaptions,
} from "../app/transcripts";

test("partials replace, final lines survive replays and late updates", () => {
	const first = { segment: 1, text: "When", final: false, revision: 1 };
	const second = { ...first, text: "When do", revision: 2 };
	const final = {
		...second,
		text: "When do you open?",
		revision: 3,
		final: true,
	};
	let lines = updateCaptions([first], second);
	expect(lines).toEqual([second]);
	lines = updateCaptions(lines, final);
	for (const stale of [first, final, { ...second, revision: 4 }])
		lines = updateCaptions(lines, stale);
	expect(lines).toEqual([final]);
	const repeat = { ...final, segment: 2, revision: 5 };
	expect(updateCaptions(lines, repeat)).toEqual([final, repeat]);
	expect(decodeCaption(new Uint8Array([0xff]))).toBeNull();
	expect(decodeCaption(new TextEncoder().encode('{"text":"bad"}'))).toBeNull();
	expect(decodeControl(new TextEncoder().encode('{"type":"interrupt"}'))).toBe(
		"interrupt",
	);
	expect(decodeControl(new TextEncoder().encode('{"interrupted":true}'))).toBe(
		"interrupt",
	);
	expect(decodeControl(new TextEncoder().encode('{"type":"resume"}'))).toBe(
		"resume",
	);
	expect(decodeControl(new Uint8Array([0xff]))).toBeNull();
	expect(decodeControl(new Uint8Array(5000))).toBeNull();
	expect(
		decodeControlEvent(
			new TextEncoder().encode('{"type":"interrupt","segment":2}'),
		),
	).toEqual({ action: "interrupt", segment: 2 });
	expect(
		decodeControlEvent(
			new TextEncoder().encode('{"type":"resume","segment":3}'),
		),
	).toEqual({ action: "resume", segment: 3 });
	expect(
		decodeControlEvent(
			new TextEncoder().encode('{"type":"answered","segment":3}'),
		),
	).toEqual({ action: "answered", segment: 3 });
	expect(
		decodeControl(new TextEncoder().encode('{"type":"answered","segment":1}')),
	).toBeNull();
});

test("denied microphone access returns to Start", async ({ page }) => {
	const code = "synthetic-mic-denial-fixture";
	await page.route("**/api/health", (route) =>
		route.fulfill({
			status: 204,
			headers: { "X-Voice-Access-Mode": "demo" },
		}),
	);
	await page.route("**/room-grants", (route) =>
		route.fulfill({
			json: {
				token: "not-a-livekit-token",
				server_url: "ws://127.0.0.1:7880",
				greeting: "Fixture",
				version: 1,
				session_id: "fixture",
			},
		}),
	);
	await page.route("**/sessions/*/end", (route) =>
		route.fulfill({ status: 200 }),
	);
	await page.addInitScript(() => {
		navigator.mediaDevices.getUserMedia = async () => {
			throw new DOMException("Denied", "NotAllowedError");
		};
	});
	await page.goto("/");
	await page.getByLabel("Local access code").fill(code);
	const start = page.getByRole("button", { name: "Start" });
	await start.click();
	await expect(page.getByText(/Microphone blocked/)).toBeVisible({
		timeout: 12000,
	});
	await expect(start).toBeEnabled();
	await expect(
		page.getByRole("region", { name: "Demo transcript" }),
	).toHaveCount(0);
});

test("speech produces partials and a single final through LiveKit", async ({
	page,
}) => {
	test.setTimeout(65000);
	const code = process.env.DEMO_ACCESS_CODE;
	test.skip(
		!code || process.platform !== "win32",
		"Requires local demo and Windows speech",
	);
	const pcm = execFileSync(
		"pwsh.exe",
		["-NoProfile", "-File", "../../services/voice-engine/synthetic_speech.ps1"],
		{ encoding: "utf8" },
	).trim();
	await page.setViewportSize({ width: 390, height: 850 });
	await page.addInitScript((base64) => {
		navigator.mediaDevices.getUserMedia = async () => {
			const ctx = new AudioContext();
			await ctx.resume();
			const destination = ctx.createMediaStreamDestination();
			const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
			const data = new Int16Array(bytes.buffer);
			const buffer = ctx.createBuffer(1, data.length, 16000);
			buffer.copyToChannel(
				Float32Array.from(data, (x) => x / 32768),
				0,
			);
			const source = ctx.createBufferSource();
			source.buffer = buffer;
			source.connect(destination);
			Object.assign(window, { speak: () => source.start() });
			return destination.stream;
		};
	}, pcm);
	await page.goto("/");
	await page.getByLabel("Local access code").fill(code ?? "");
	await page.getByRole("button", { name: "Start" }).click();
	await expect(page.getByText(/Test tone received/)).toBeVisible({
		timeout: 21500,
	});
	await page.evaluate(() => Reflect.get(window, "speak")());
	const panel = page.getByRole("region", { name: "Demo transcript" });
	const partial = panel.locator('[data-final="false"]');
	await expect(partial).toHaveText("When do", { timeout: 12000 });
	await expect(panel.locator('[data-final="true"]')).toHaveText(
		["When do you open on Sunday?"],
		{ timeout: 12000 },
	);
	await expect(partial).toHaveCount(0);
	await page.getByRole("button", { name: "Stop" }).click();
	await expect(panel).toHaveCount(0);
});

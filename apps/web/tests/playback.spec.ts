import { expect, test } from "@playwright/test";
import { createPlayback } from "../app/playback";

test("duplicate subscriptions are ignored and a detached track can play again", async ({
	page,
}) => {
	await page.addScriptTag({
		content: `window.makePlayback = ${createPlayback.toString()};`,
	});
	const result = await page.evaluate(async () => {
		const make: typeof createPlayback = Reflect.get(window, "makePlayback");
		const context = new AudioContext();
		const destination = context.createMediaStreamDestination();
		const [track] = destination.stream.getAudioTracks();
		const audio = document.createElement("audio");
		let calls = 0;
		let failures = 0;
		let rejectFirst: () => void = () => {};
		audio.play = async () => {
			if (++calls === 1)
				await new Promise<void>((_, reject) => {
					rejectFirst = () => reject(new Error("detached"));
				});
		};
		const player = make(
			audio,
			() => {},
			() => failures++,
		);
		const first = player.play(track);
		await player.play(track);
		player.remove(track);
		const resumed = await player.play(track);
		rejectFirst();
		await first;
		player.close();
		await player.play(track);
		track.stop();
		await context.close();
		return { calls, failures, resumed, detached: audio.srcObject === null };
	});
	expect(result).toEqual({
		calls: 2,
		failures: 0,
		resumed: true,
		detached: true,
	});
});

test("interruption detaches playback immediately and keeps stale audio stopped until resume", async ({
	page,
}) => {
	await page.addScriptTag({
		content: `window.makePlayback = ${createPlayback.toString()};`,
	});
	const result = await page.evaluate(async () => {
		const make: typeof createPlayback = Reflect.get(window, "makePlayback");
		const context = new AudioContext();
		const destination = context.createMediaStreamDestination();
		const [track] = destination.stream.getAudioTracks();
		const audio = document.createElement("audio");
		const states: boolean[] = [];
		let calls = 0;
		let failures = 0;
		let rejectInitial: () => void = () => {};
		audio.play = async () => {
			if (++calls === 1) {
				await new Promise<void>((_, reject) => {
					rejectInitial = () => reject(new Error("interrupted"));
				});
			}
		};
		const player = make(
			audio,
			(speaking) => states.push(speaking),
			() => failures++,
		);
		const first = player.play(track);
		const attachedBeforeInterrupt = audio.srcObject !== null;
		player.interrupt();
		const detachedOnInterrupt = audio.srcObject === null;
		const interruptedState = player.isInterrupted();
		rejectInitial();
		await first;
		await player.play(track);
		const stayedStoppedOnDuplicatePlay =
			audio.srcObject === null && player.isInterrupted();
		const [replacement] = context
			.createMediaStreamDestination()
			.stream.getAudioTracks();
		player.remove(track);
		await player.play(replacement);
		const stayedStoppedAfterReplacement =
			audio.srcObject === null && player.isInterrupted();
		const resumed = await player.resume();
		replacement.stop();
		const reattachedOnResume =
			audio.srcObject !== null && !player.isInterrupted();
		player.close();
		track.stop();
		await context.close();
		return {
			calls,
			failures,
			states,
			attachedBeforeInterrupt,
			detachedOnInterrupt,
			interruptedState,
			stayedStoppedOnDuplicatePlay,
			stayedStoppedAfterReplacement,
			resumed,
			reattachedOnResume,
			detachedAfterClose: audio.srcObject === null,
		};
	});
	expect(result).toEqual({
		calls: 2,
		failures: 0,
		states: [],
		attachedBeforeInterrupt: true,
		detachedOnInterrupt: true,
		interruptedState: true,
		stayedStoppedOnDuplicatePlay: true,
		stayedStoppedAfterReplacement: true,
		resumed: true,
		reattachedOnResume: true,
		detachedAfterClose: true,
	});
});

test("two replies on one agent track play once and stop cleanly", async ({
	page,
}) => {
	const code = process.env.R4_TEST_CODE;
	test.setTimeout(60000);
	test.skip(!code, "Requires local two-tone fixture");
	await page.addInitScript(() => {
		// Supply a silent microphone without waiting for OS device startup.
		navigator.mediaDevices.getUserMedia = async () => {
			const context = new AudioContext();
			await context.resume();
			return context.createMediaStreamDestination().stream;
		};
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
	await expect(state).toHaveText("Listening", { timeout: 15000 });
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

test("a browser playback block can be retried on the same track", async ({
	page,
}) => {
	await page.addScriptTag({
		content: `window.makePlayback = ${createPlayback.toString()};`,
	});
	const result = await page.evaluate(async () => {
		const make: typeof createPlayback = Reflect.get(window, "makePlayback");
		const context = new AudioContext();
		const [track] = context
			.createMediaStreamDestination()
			.stream.getAudioTracks();
		const audio = document.createElement("audio");
		const errors: string[] = [];
		let attempts = 0;
		audio.play = async () => {
			if (++attempts === 1)
				throw new DOMException("Audio blocked", "NotAllowedError");
		};
		const player = make(
			audio,
			() => {},
			(error) =>
				errors.push(error instanceof DOMException ? error.name : "unexpected"),
		);
		const first = await player.play(track);
		const retry = await player.retry();
		player.close();
		track.stop();
		await context.close();
		return { first, retry, errors };
	});
	expect(result).toEqual({
		first: false,
		retry: true,
		errors: ["NotAllowedError"],
	});
});

test("a valid resume between subscriptions allows the next track to play", async ({
	page,
}) => {
	await page.addScriptTag({
		content: `window.makePlayback = ${createPlayback.toString()};`,
	});
	const result = await page.evaluate(async () => {
		const make: typeof createPlayback = Reflect.get(window, "makePlayback");
		const context = new AudioContext();
		const audio = document.createElement("audio");
		audio.play = async () => {};
		const player = make(
			audio,
			() => {},
			() => {},
		);
		const [track] = context
			.createMediaStreamDestination()
			.stream.getAudioTracks();
		player.interrupt();
		await player.resume();
		const started = await player.play(track);
		const attached = audio.srcObject !== null;
		player.close();
		track.stop();
		await context.close();
		return { started, attached };
	});
	expect(result).toEqual({ started: true, attached: true });
});

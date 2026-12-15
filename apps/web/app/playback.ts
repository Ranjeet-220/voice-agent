// One output per session. The analyser is intentionally not connected to speakers.
export function createPlayback(
	output: HTMLAudioElement,
	onSpeaking: (speaking: boolean) => void,
	onFailure: () => void,
) {
	const context = new AudioContext();
	const analyser = context.createAnalyser();
	analyser.fftSize = 1024;
	const samples = new Float32Array(analyser.fftSize);
	let source: MediaStreamAudioSourceNode | undefined;
	let active: MediaStreamTrack | undefined;
	let speaking = false;
	let interrupted = false;
	let lastSound = -Infinity;
	let closed = false;
	let attachment = 0;
	function report(value: boolean) {
		if (speaking === value) return;
		speaking = value;
		onSpeaking(value);
	}
	function detach() {
		attachment++;
		source?.disconnect();
		source = undefined;
		output.pause();
		output.srcObject = null;
		lastSound = -Infinity;
		report(false);
	}
	async function attach(track: MediaStreamTrack) {
		const current = attachment;
		try {
			const stream = new MediaStream([track]);
			source = context.createMediaStreamSource(stream);
			source.connect(analyser);
			output.srcObject = stream;
			await Promise.all([context.resume(), output.play()]);
			return current === attachment;
		} catch {
			if (current === attachment) onFailure();
			return false;
		}
	}
	const timer = window.setInterval(() => {
		if (
			!active ||
			interrupted ||
			output.paused ||
			active.muted ||
			active.readyState === "ended"
		) {
			report(false);
			return;
		}
		analyser.getFloatTimeDomainData(samples);
		let energy = 0;
		for (const sample of samples) energy += sample * sample;
		const now = performance.now();
		// Keep the indicator steady across short pauses between syllables.
		if (energy / samples.length > 0.000025) lastSound = now;
		report(now - lastSound < 280);
	}, 40);
	function ended() {
		if (active) remove(active);
	}
	function remove(track: MediaStreamTrack) {
		if (track !== active) return;
		track.removeEventListener("ended", ended);
		active = undefined;
		interrupted = false;
		detach();
	}
	return {
		async play(track: MediaStreamTrack) {
			if (
				closed ||
				track.kind !== "audio" ||
				track.readyState === "ended" ||
				track === active
			)
				return;
			if (active) remove(active);
			active = track;
			track.addEventListener("ended", ended);
			interrupted = false;
			return attach(track);
		},
		interrupt() {
			if (closed || interrupted) return;
			interrupted = true;
			if (active) detach();
		},
		async resume() {
			if (closed || !active || !interrupted || active.readyState === "ended")
				return false;
			interrupted = false;
			return attach(active);
		},
		isInterrupted() {
			return interrupted;
		},
		remove,
		close() {
			if (closed) return;
			closed = true;
			window.clearInterval(timer);
			if (active) remove(active);
			analyser.disconnect();
			void context.close();
		},
	};
}

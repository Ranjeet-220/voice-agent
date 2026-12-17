// One output per session. The analyser is intentionally not connected to speakers.
export function createPlayback(
	output: HTMLAudioElement,
	onSpeaking: (speaking: boolean) => void,
	onFailure: (error: unknown) => void,
) {
	const context = new AudioContext();
	const analyser = context.createAnalyser();
	analyser.fftSize = 1024;
	const samples = new Float32Array(analyser.fftSize);
	let source: MediaStreamAudioSourceNode | undefined;
	let sourceTrack: MediaStreamTrack | undefined;
	const drainAudio = output.ownerDocument.createElement("audio");
	drainAudio.muted = true;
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
	function stopDrain() {
		drainAudio.pause();
		drainAudio.srcObject = null;
	}
	function startDrain(track: MediaStreamTrack) {
		stopDrain();
		if (closed || track.readyState === "ended") return;
		// Keep a detached muted element consuming WebRTC audio so interrupted frames do not buffer until resume.
		drainAudio.srcObject = new MediaStream([track]);
		void drainAudio.play().catch(() => {});
	}
	function detach(clearSource = true) {
		attachment++;
		stopDrain();
		source?.disconnect();
		if (clearSource) {
			source = undefined;
			sourceTrack = undefined;
		}
		output.pause();
		output.srcObject = null;
		lastSound = -Infinity;
		report(false);
	}
	async function attach(track: MediaStreamTrack) {
		const current = attachment;
		try {
			const stream = new MediaStream([track]);
			// Reuse one MediaStreamAudioSourceNode per track across interrupt/resume.
			if (!source || sourceTrack !== track) {
				source?.disconnect();
				source = context.createMediaStreamSource(stream);
				sourceTrack = track;
			}
			source.connect(analyser);
			output.srcObject = stream;
			await Promise.all([context.resume(), output.play()]);
			if (current === attachment) stopDrain();
			return current === attachment;
		} catch (error) {
			if (current === attachment) onFailure(error);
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
			if (interrupted) {
				startDrain(track);
				return false;
			}
			return attach(track);
		},
		async retry() {
			if (closed || !active || interrupted || active.readyState === "ended")
				return false;
			detach(false);
			return attach(active);
		},
		interrupt() {
			if (closed || interrupted) return;
			interrupted = true;
			if (active) {
				detach(false);
				startDrain(active);
			}
		},
		async resume() {
			if (closed || !interrupted) return false;
			// A valid resume can arrive before LiveKit delivers the next track.
			interrupted = false;
			if (!active || active.readyState === "ended") return false;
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

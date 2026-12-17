"use client";

import {
	createAudioAnalyser,
	createLocalAudioTrack,
	type LocalAudioTrack,
	Room,
	RoomEvent,
	Track,
} from "livekit-client";
import createClient from "openapi-fetch";
import { useEffect, useRef, useState } from "react";
import type { components, paths } from "../../../packages/api-client/schema";
import AssistantEditor from "./assistant";
import CallerLink from "./caller-link";
import HoursEditor from "./hours";
import { createPlayback } from "./playback";
import SessionsReview from "./sessions";
import {
	type Caption,
	decodeCaption,
	decodeControlEvent,
	updateCaptions,
} from "./transcripts";

const client = createClient<paths>();
const initial =
	"Start to share your microphone. Wait for Listening before you speak.";
type SessionReason = components["schemas"]["SessionEndRequest"]["reason"];
type SessionOutcome = components["schemas"]["SessionEndRequest"]["outcome"];

type Audience =
	| { kind: "demo" }
	| { kind: "owner"; workspaces: string[] }
	| { kind: "caller"; token: string };

export default function AudioCheck({
	online,
	audience = { kind: "demo" },
}: {
	online: boolean;
	audience?: Audience;
}) {
	const [workspace, setWorkspace] = useState(
		audience.kind === "owner" ? (audience.workspaces[0] ?? "") : "demo",
	);
	function demoCode() {
		return audience.kind === "demo"
			? access.current?.value.trim() || undefined
			: "";
	}
	const [language, setLanguage] = useState("multi");
	const [active, setActive] = useState(false);
	const [speaking, setSpeaking] = useState(false);
	const [listening, setListening] = useState(false);
	const [epoch, setEpoch] = useState(0);
	const [greeting, setGreeting] = useState("");
	const [replies, setReplies] = useState<Caption[]>([]);
	const [lines, setLines] = useState<Caption[]>([]);
	const [message, setMessage] = useState(initial);
	const access = useRef<HTMLInputElement>(null);
	const audio = useRef<HTMLAudioElement>(null);
	const level = useRef<HTMLMeterElement>(null);
	const [inputName, setInputName] = useState("");
	const [playbackBlocked, setPlaybackBlocked] = useState(false);
	const enablePlayback = useRef<(() => Promise<void>) | null>(null);
	const pendingDisconnect = useRef<Promise<void>>(Promise.resolve());
	const speakingRef = useRef(false);
	const current = useRef<
		| null
		| ((
				reason: string,
				endReason?: SessionReason,
				endOutcome?: SessionOutcome,
		  ) => void)
	>(null);
	useEffect(() => {
		const cleanup = () => current.current?.("Audio stopped.", "hangup");
		window.addEventListener("pagehide", cleanup);
		return () => {
			window.removeEventListener("pagehide", cleanup);
			cleanup();
		};
	}, []);

	function resetSession() {
		if (current.current) {
			current.current("Conversation reset. Microphone off.");
			return;
		}
		setLines([]);
		setReplies([]);
		setGreeting("");
		setListening(false);
		setSpeaking(false);
		speakingRef.current = false;
		setMessage(initial);
	}

	async function start() {
		if (current.current) return;
		const code = demoCode();
		if (audience.kind === "demo" && !code) {
			setMessage("Enter your local access code.");
			access.current?.focus();
			return;
		}
		const targetWorkspace = workspace;
		const room = new Room();
		const output = audio.current;
		const controller = new AbortController();
		let playback: ReturnType<typeof createPlayback> | undefined;
		let mic: LocalAudioTrack | undefined;
		let lastTranscriptSegment = 0;
		let lastReplySegment = 0;
		let minReplySegment = 1;
		let replyActive = false;
		let replyRevision = 0;
		let sessionId: string | undefined;
		let connectedAt: number | undefined;
		let timer: ReturnType<typeof setTimeout>;
		let answered = false;
		let micReady = false;
		let agentReady = false;
		let heardInput = false;
		let heardOutput = false;
		function beginConnectedCall() {
			if (!micReady || !agentReady || connectedAt !== undefined) return;
			connectedAt = performance.now();
			clearTimeout(timer);
			// The worker ends calls first; this is only a client-side safety net.
			timer = setTimeout(() => stop(endStatus(), "time_limit"), 135000);
			setListening(true);
		}
		async function resumePlayback() {
			if (!(await playback?.resume()) || controller.signal.aborted) return;
			// The first subscription may have arrived while playback was interrupted.
			agentReady = true;
			beginConnectedCall();
		}
		function endStatus() {
			if (!agentReady) return "Assistant did not connect. Start again.";
			if (heardOutput || answered) return "Test ended. Microphone off.";
			if (lastReplySegment)
				return "Reply received without audible playback. Check your speaker and tab volume.";
			if (lastTranscriptSegment)
				return "Speech recognized, but no reply arrived. Try again.";
			return heardInput
				? "Mic activity detected, but no words recognized. Try a full question, then pause."
				: "No microphone signal. Check the input selected in your browser.";
		}
		function stop(
			reason: string,
			endReason: SessionReason = "hangup",
			endOutcome?: SessionOutcome,
		) {
			if (current.current !== stop) return;
			current.current = null;
			clearTimeout(timer);
			controller.abort();
			const endingSessionId = sessionId;
			sessionId = undefined;
			if (endingSessionId && audience.kind !== "caller") {
				const durationMs = Math.max(
					0,
					connectedAt === undefined
						? 0
						: Math.round(performance.now() - connectedAt),
				);
				const outcome: SessionOutcome =
					endOutcome ?? (answered ? "answered" : "no_speech");
				void client
					.POST("/workspaces/{workspace}/sessions/{session_id}/end", {
						params: {
							path: {
								workspace: targetWorkspace,
								session_id: endingSessionId,
							},
						},
						headers: code ? { Authorization: `Bearer ${code}` } : undefined,
						body: {
							reason: endReason,
							outcome,
							duration_ms: durationMs,
						},
						cache: "no-store",
					})
					.catch(() => {});
			}
			setLines([]);
			setReplies([]);
			setGreeting("");
			mic?.stop();
			playback?.close();
			enablePlayback.current = null;
			setPlaybackBlocked(false);
			speakingRef.current = false;
			setListening(false);
			setSpeaking(false);
			room.removeAllListeners();
			pendingDisconnect.current = room.disconnect().catch(() => {});
			setInputName("");
			setMessage(
				reason === "Audio stopped. Microphone off." &&
					agentReady &&
					!heardOutput
					? endStatus()
					: reason,
			);
			setActive(false);
		}
		function interruptReply(targetSegment?: number) {
			// A late interrupt must not detach a newer reply or discard its draft.
			if (
				targetSegment !== undefined &&
				(targetSegment < minReplySegment || targetSegment < lastReplySegment)
			)
				return;
			const wasPlaying = speakingRef.current || replyActive;
			playback?.interrupt();
			speakingRef.current = false;
			setSpeaking(false);
			replyActive = false;
			const blockedSegment = Math.max(
				lastReplySegment,
				targetSegment ?? (wasPlaying ? 1 : 0),
			);
			if (blockedSegment > 0) {
				minReplySegment = Math.max(minReplySegment, blockedSegment + 1);
			}
			setReplies((previous) => previous.filter((item) => item.final));
			if (wasPlaying) setMessage("Playback interrupted. Listening…");
		}
		current.current = stop;
		timer = setTimeout(
			() =>
				stop(
					"Microphone or connection timed out. Try again.",
					"error",
					"failed",
				),
			45000,
		);
		setLines([]);
		setReplies([]);
		setGreeting("");
		setListening(false);
		setSpeaking(false);
		speakingRef.current = false;
		setActive(true);
		setMessage("Connecting to the local audio server…");
		try {
			await pendingDisconnect.current;
			if (controller.signal.aborted) return;
			if (!output) throw new Error();
			playback = createPlayback(
				output,
				(value) => {
					if (value) heardOutput = true;
					speakingRef.current = value;
					setSpeaking(value);
				},
				(error) => {
					if (
						error instanceof DOMException &&
						error.name === "NotAllowedError"
					) {
						setPlaybackBlocked(true);
						setMessage("Tap Enable sound to hear the assistant.");
						return;
					}
					stop(
						"Could not play assistant audio. Start again.",
						"error",
						"failed",
					);
				},
			);
			enablePlayback.current = async () => {
				const started = await playback?.retry();
				if (!started || controller.signal.aborted) return;
				agentReady = true;
				setPlaybackBlocked(false);
				beginConnectedCall();
				setMessage("Assistant audio connected.");
			};
			const grant =
				audience.kind === "caller"
					? await fetch("/caller/room-grants", {
							method: "POST",
							headers: { "Content-Type": "application/json" },
							body: JSON.stringify({ token: audience.token }),
							credentials: "omit",
							signal: controller.signal,
							cache: "no-store",
						}).then(async (response) => ({
							response,
							data: response.ok
								? ((await response.json()) as components["schemas"]["RoomGrant"])
								: undefined,
						}))
					: await client.POST("/workspaces/{workspace}/room-grants", {
							params: { path: { workspace: targetWorkspace } },
							headers: code ? { Authorization: `Bearer ${code}` } : undefined,
							signal: controller.signal,
							cache: "no-store",
						});
			const { data, response } = grant;
			if (controller.signal.aborted) return;
			if (!data) {
				stop(
					response.status === 429
						? "This business is busy or has reached its test-call limit. Try again later."
						: audience.kind === "caller"
							? "This call link could not start a call. Ask the business for a fresh link."
							: response.status === 401
								? audience.kind === "owner"
									? "Your session expired. Sign in again."
									: "Check your local access code."
								: response.status === 403
									? "Access denied for this workspace."
									: "Audio is unavailable. Check the API configuration.",
					"error",
					"failed",
				);
				return;
			}
			sessionId = data.session_id;
			setGreeting(data.greeting);
			room.on(RoomEvent.Disconnected, () =>
				stop("Disconnected. Microphone off.", "hangup"),
			);
			room.on(RoomEvent.ParticipantDisconnected, (participant) => {
				if (participant.isAgent && agentReady) stop(endStatus(), "hangup");
			});
			room.on(RoomEvent.TrackMuted, (publication, participant) => {
				if (
					controller.signal.aborted ||
					!participant.isAgent ||
					publication.kind !== Track.Kind.Audio
				)
					return;
				interruptReply();
			});
			room.on(RoomEvent.TrackUnmuted, (publication, participant) => {
				if (
					controller.signal.aborted ||
					!participant.isAgent ||
					publication.kind !== Track.Kind.Audio
				)
					return;
				if (lastReplySegment >= minReplySegment) {
					void resumePlayback();
				}
			});
			room.on(RoomEvent.DataReceived, (bytes, sender, _, topic) => {
				if (controller.signal.aborted || !sender?.isAgent) return;
				if (topic === "demo.control.v1") {
					const event = decodeControlEvent(bytes);
					if (!event) return;
					if (event.action === "interrupt") {
						interruptReply(event.segment);
					} else if (event.action === "resume") {
						const valid =
							event.segment !== undefined
								? event.segment >= minReplySegment
								: lastReplySegment >= minReplySegment;
						if (valid) void resumePlayback();
					} else if (event.action === "answered") {
						const valid =
							event.segment === undefined || event.segment >= minReplySegment;
						if (valid && !playback?.isInterrupted()) answered = true;
					}
					return;
				}
				if (topic === "demo.reply.v1") {
					const event = decodeControlEvent(bytes);
					if (event?.action === "interrupt") {
						interruptReply(event.segment);
						return;
					}
					const item = decodeCaption(bytes);
					if (
						!item ||
						item.revision <= replyRevision ||
						item.segment < lastReplySegment ||
						item.segment < minReplySegment
					)
						return;
					lastReplySegment = item.segment;
					replyRevision = item.revision;
					replyActive = !item.final;
					if (playback?.isInterrupted()) void resumePlayback();
					setReplies((lines) => updateCaptions(lines, item));
					setMessage("Reply received.");
					return;
				}
				if (topic === "demo.transcript.v1") {
					const item = decodeCaption(bytes);
					if (!item) return;
					if (
						(speakingRef.current || replyActive) &&
						item.segment > lastTranscriptSegment
					) {
						interruptReply();
					}
					lastTranscriptSegment = Math.max(lastTranscriptSegment, item.segment);
					setLines((lines) => updateCaptions(lines, item));
					setMessage(
						item.final
							? "Speech recognized. Preparing a reply…"
							: "Hearing speech…",
					);
				}
			});
			room.on(RoomEvent.TrackSubscribed, (track, publication, sender) => {
				if (
					!sender.isAgent ||
					track.kind !== Track.Kind.Audio ||
					controller.signal.aborted
				)
					return;
				void playback?.play(track.mediaStreamTrack).then((started) => {
					if (started && !controller.signal.aborted) {
						agentReady = true;
						beginConnectedCall();
						setMessage(
							publication.trackName === "test-tone"
								? "Test tone received. Speak, then pause to see a sample transcript."
								: "Assistant audio connected.",
						);
					}
				});
			});
			room.on(RoomEvent.TrackUnsubscribed, (track, _publication, sender) => {
				if (!sender.isAgent || track.kind !== Track.Kind.Audio) return;
				playback?.remove(track.mediaStreamTrack);
			});
			setMessage("Allow microphone access to continue.");
			mic = await createLocalAudioTrack({
				autoGainControl: true,
				echoCancellation: true,
				noiseSuppression: true,
			});
			if (controller.signal.aborted) {
				mic.stop();
				return;
			}
			mic.mediaStreamTrack.onended = () =>
				stop("Microphone disconnected.", "hangup");
			setInputName(mic.mediaStreamTrack.label || "Microphone");
			const monitor = createAudioAnalyser(mic, { fftSize: 2048 });
			const samples = new Float32Array(monitor.analyser.fftSize);
			const meterTimer = window.setInterval(() => {
				monitor.analyser.getFloatTimeDomainData(samples);
				let energy = 0;
				for (const sample of samples) energy += sample * sample;
				const rms = Math.sqrt(energy / samples.length);
				if (rms > 0.003) heardInput = true;
				if (level.current) level.current.value = Math.min(1, rms * 10);
			}, 80);
			controller.signal.addEventListener(
				"abort",
				() => {
					window.clearInterval(meterTimer);
					void monitor.cleanup();
				},
				{ once: true },
			);
			setMessage("Microphone on. Connecting to LiveKit…");
			await room.connect(data.server_url, data.token);
			if (controller.signal.aborted) {
				await room.disconnect();
				return;
			}
			setMessage("Microphone on. Waiting for the assistant…");
			await room.localParticipant.publishTrack(mic, {
				source: Track.Source.Microphone,
				name: `voice-${language}`,
			});
			if (!controller.signal.aborted) {
				micReady = true;
				beginConnectedCall();
			}
		} catch (error) {
			stop(
				error instanceof DOMException && error.name === "NotAllowedError"
					? "Microphone blocked. Allow access in your browser and try again."
					: "Could not start audio. Check your microphone and connection, then try again.",
				"error",
				"failed",
			);
		}
	}
	return (
		<div className="audio-check">
			{audience.kind === "owner" && (
				<div id="pilot-call" className="pilot-block-heading">
					<span className="pilot-step">01</span>
					<div>
						<strong>Test call</strong>
						<p>Try the same browser call your customers will use.</p>
						<button
							type="button"
							className="pilot-secondary pilot-shortcut"
							onClick={() => {
								const panel = document.querySelector<HTMLDetailsElement>(
									"#pilot-hours details",
								);
								if (panel) {
									panel.open = true;
									panel.querySelector("select")?.focus();
								}
							}}
						>
							Try without a microphone
						</button>
					</div>
				</div>
			)}
			{audience.kind !== "caller" && (
				<>
					<label htmlFor="workspace">Workspace</label>
					<select
						id="workspace"
						value={workspace}
						disabled={active}
						onChange={(event) => {
							setWorkspace(event.target.value);
							setEpoch((value) => value + 1);
						}}
					>
						{audience.kind === "demo" ? (
							<>
								<option value="demo">Demo workspace</option>
								<option value="business-a">Business A</option>
								<option value="business-b">Business B</option>
							</>
						) : (
							audience.workspaces.map((name) => (
								<option key={name} value={name}>
									{name}
								</option>
							))
						)}
					</select>
				</>
			)}
			<label htmlFor="speech-language">Spoken language</label>
			<select
				id="speech-language"
				value={language}
				disabled={active}
				onChange={(event) => setLanguage(event.target.value)}
			>
				<option value="multi">Hindi + English (automatic)</option>
				<option value="en-IN">English (India)</option>
				<option value="hi">हिन्दी (Hindi)</option>
			</select>
			{audience.kind === "demo" && (
				<>
					<label htmlFor="access">Local access code</label>
					<input
						type="password"
						id="access"
						ref={access}
						onChange={() => setEpoch((value) => value + 1)}
						disabled={active}
						autoComplete="off"
						placeholder="Enter your demo code"
					/>
				</>
			)}
			{active ? (
				<div className="session-actions">
					<button
						type="button"
						className="stop"
						onClick={() =>
							current.current?.("Audio stopped. Microphone off.", "hangup")
						}
					>
						Stop
					</button>
					<button type="button" className="reset" onClick={resetSession}>
						Reset
					</button>
				</div>
			) : (
				<div className="session-actions">
					<button type="button" disabled={!online} onClick={start}>
						Start
					</button>
					{message !== initial && (
						<button type="button" className="reset" onClick={resetSession}>
							Reset
						</button>
					)}
				</div>
			)}
			{active && playbackBlocked && (
				<button type="button" onClick={() => void enablePlayback.current?.()}>
					Enable sound
				</button>
			)}
			{active && (listening || speaking) && (
				<div
					className="voice-state"
					data-speaking={speaking}
					aria-live="polite"
				>
					<span aria-hidden="true" />
					{speaking ? "Assistant speaking" : "Listening"}
				</div>
			)}
			<p aria-live="polite">{message}</p>
			{active && inputName && (
				<div className="mic-level">
					<span>{inputName}</span>
					<meter ref={level} min={0} max={1} aria-label="Microphone level" />
				</div>
			)}
			{active && (
				<section className="transcript" aria-label="Demo transcript">
					<strong>
						{lines.at(-1)?.final === false
							? "Draft · still listening"
							: "Demo transcript"}
					</strong>
					<small>Stop clears the transcript.</small>
					<div aria-live="polite" aria-relevant="additions text">
						{lines.length === 0 ? (
							<p>
								{listening
									? "Ask about a weekday, then pause. रविवार को खुले हैं?"
									: "Waiting for the assistant…"}
							</p>
						) : (
							lines.map((line) => (
								<p key={line.segment} data-final={line.final}>
									{line.text}
								</p>
							))
						)}
					</div>
				</section>
			)}
			{active && (greeting || replies.length > 0) && (
				<section className="transcript" aria-label="Assistant replies">
					<strong>Assistant</strong>
					<p>{greeting}</p>
					{replies.map((reply) => (
						<p key={reply.segment} aria-live="polite" data-final={reply.final}>
							{reply.text}
						</p>
					))}
				</section>
			)}
			{audience.kind !== "caller" && (
				<div hidden={active} className="pilot-tools">
					{audience.kind === "owner" && (
						<div id="pilot-access">
							<CallerLink key={workspace} workspace={workspace} />
						</div>
					)}
					<AssistantEditor
						key={`assistant-${workspace}-${epoch}`}
						code={demoCode}
						workspace={workspace}
					/>
					<div id="pilot-hours">
						<HoursEditor
							key={`hours-${workspace}-${epoch}`}
							code={demoCode}
							workspace={workspace}
						/>
					</div>
					<div id="pilot-history">
						<SessionsReview
							key={`sessions-${workspace}-${epoch}`}
							code={demoCode}
							workspace={workspace}
						/>
					</div>
				</div>
			)}
			<audio ref={audio}>
				<track kind="captions" />
			</audio>
		</div>
	);
}

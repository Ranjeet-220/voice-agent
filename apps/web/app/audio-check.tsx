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

export default function AudioCheck({ online }: { online: boolean }) {
	const [workspace, setWorkspace] = useState("demo");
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
		const code = access.current?.value.trim();
		if (!code) {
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
		let replyFloor = 0;
		let sessionId: string | undefined;
		const startedAt = performance.now();
		let answered = false;
		let micReady = false;
		let agentReady = false;
		let heardInput = false;
		let heardOutput = false;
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
		const timer = setTimeout(() => stop(endStatus(), "time_limit"), 25000);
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
			if (endingSessionId) {
				const durationMs = Math.max(
					0,
					Math.round(performance.now() - startedAt),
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
						headers: { Authorization: `Bearer ${code}` },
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
			replyFloor = replyRevision;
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
				() => stop("Allow audio playback and try again.", "error", "failed"),
			);
			const { data, response } = await client.POST(
				"/workspaces/{workspace}/room-grants",
				{
					params: { path: { workspace: targetWorkspace } },
					headers: { Authorization: `Bearer ${code}` },
					signal: controller.signal,
					cache: "no-store",
				},
			);
			if (controller.signal.aborted) return;
			if (!data) {
				stop(
					response.status === 401
						? "Check your local access code."
						: response.status === 403
							? "Access denied for this workspace."
							: "Local audio is unavailable. Check the API configuration.",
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
				if (lastReplySegment >= minReplySegment || minReplySegment === 1) {
					void playback?.resume();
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
						if (valid) void playback?.resume();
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
						item.revision <= replyFloor ||
						item.segment < minReplySegment
					)
						return;
					lastReplySegment = Math.max(lastReplySegment, item.segment);
					replyRevision = Math.max(replyRevision, item.revision);
					replyActive = !item.final;
					if (playback?.isInterrupted()) void playback.resume();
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
						setListening(micReady);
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
			await room.connect("ws://127.0.0.1:7880", data.token);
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
				setListening(agentReady);
			}
		} catch (error) {
			stop(
				error instanceof DOMException && error.name === "NotAllowedError"
					? "Microphone blocked. Allow access in your browser and try again."
					: "Could not start audio. Check your microphone and local LiveKit server.",
				"error",
				"failed",
			);
		}
	}
	return (
		<div className="audio-check">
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
				<option value="demo">Demo workspace</option>
				<option value="business-a">Business A</option>
				<option value="business-b">Business B</option>
			</select>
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
			<div hidden={active}>
				<AssistantEditor
					key={`assistant-${workspace}-${epoch}`}
					code={() => access.current?.value.trim() ?? ""}
					workspace={workspace}
				/>
				<HoursEditor
					key={`hours-${workspace}-${epoch}`}
					code={() => access.current?.value.trim() ?? ""}
					workspace={workspace}
				/>
				<SessionsReview
					key={`sessions-${workspace}-${epoch}`}
					code={() => access.current?.value.trim() ?? ""}
					workspace={workspace}
				/>
			</div>
			<audio ref={audio}>
				<track kind="captions" />
			</audio>
		</div>
	);
}

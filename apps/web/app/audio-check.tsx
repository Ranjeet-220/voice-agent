"use client";

import {
	createLocalAudioTrack,
	type LocalAudioTrack,
	Room,
	RoomEvent,
	Track,
} from "livekit-client";
import createClient from "openapi-fetch";
import { useEffect, useRef, useState } from "react";
import type { paths } from "../../../packages/api-client/schema";
import AssistantEditor from "./assistant";
import { createPlayback } from "./playback";
import {
	type Caption,
	decodeCaption,
	decodeControl,
	updateCaptions,
} from "./transcripts";

const client = createClient<paths>();
const initial = "Start to share your microphone and hear a short test tone.";
export default function AudioCheck({ online }: { online: boolean }) {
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
	const current = useRef<null | ((reason: string) => void)>(null);
	const pendingDisconnect = useRef<Promise<void>>(Promise.resolve());
	const speakingRef = useRef(false);
	useEffect(() => {
		const cleanup = () => current.current?.("Audio stopped.");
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
		const room = new Room();
		const output = audio.current;
		const controller = new AbortController();
		let playback: ReturnType<typeof createPlayback> | undefined;
		let mic: LocalAudioTrack | undefined;
		let lastTranscriptSegment = 0;
		let replyActive = false;
		let replyRevision = 0;
		let replyFloor = 0;
		const timer = setTimeout(() => stop("Test ended. Microphone off."), 25000);
		function stop(reason: string) {
			if (current.current !== stop) return;
			current.current = null;
			clearTimeout(timer);
			controller.abort();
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
			setMessage(reason);
			setActive(false);
		}
		function interruptReply() {
			const wasPlaying = speakingRef.current || replyActive;
			playback?.interrupt();
			speakingRef.current = false;
			setSpeaking(false);
			replyActive = false;
			replyFloor = replyRevision;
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
					speakingRef.current = value;
					setSpeaking(value);
				},
				() => stop("Allow audio playback and try again."),
			);
			const { data, response } = await client.POST("/room-grants", {
				headers: { Authorization: `Bearer ${code}` },
				signal: controller.signal,
				cache: "no-store",
			});
			if (controller.signal.aborted) return;
			if (!data) {
				stop(
					response.status === 401
						? "Check your local access code."
						: "Local audio is unavailable. Check the API configuration.",
				);
				return;
			}
			setGreeting(data.greeting);
			room.on(RoomEvent.Disconnected, () =>
				stop("Disconnected. Microphone off."),
			);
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
				void playback?.resume();
			});
			room.on(RoomEvent.DataReceived, (bytes, sender, _, topic) => {
				if (controller.signal.aborted || !sender?.isAgent) return;
				if (topic === "demo.control.v1") {
					const action = decodeControl(bytes);
					if (action === "interrupt") interruptReply();
					else if (action === "resume") void playback?.resume();
					return;
				}
				if (topic === "demo.reply.v1") {
					const action = decodeControl(bytes);
					if (action === "interrupt") {
						interruptReply();
						return;
					}
					const item = decodeCaption(bytes);
					if (!item || item.revision <= replyFloor) return;
					replyRevision = Math.max(replyRevision, item.revision);
					replyActive = !item.final;
					if (playback?.isInterrupted()) void playback.resume();
					setReplies((lines) => updateCaptions(lines, item));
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
					if (started && !controller.signal.aborted)
						setMessage(
							publication.trackName === "test-tone"
								? "Test tone received. Speak, then pause to see a sample transcript."
								: "Assistant audio connected.",
						);
				});
			});
			room.on(RoomEvent.TrackUnsubscribed, (track, _publication, sender) => {
				if (!sender.isAgent || track.kind !== Track.Kind.Audio) return;
				playback?.remove(track.mediaStreamTrack);
			});
			setMessage("Allow microphone access to continue.");
			mic = await createLocalAudioTrack();
			if (controller.signal.aborted) {
				mic.stop();
				return;
			}
			mic.mediaStreamTrack.onended = () => stop("Microphone disconnected.");
			setMessage("Microphone on. Connecting to LiveKit…");
			await room.connect("ws://127.0.0.1:7880", data.token);
			if (controller.signal.aborted) {
				await room.disconnect();
				return;
			}
			setMessage("Microphone on. Waiting for the assistant…");
			await room.localParticipant.publishTrack(mic, {
				source: Track.Source.Microphone,
			});
			if (!controller.signal.aborted) setListening(true);
		} catch (error) {
			stop(
				error instanceof DOMException && error.name === "NotAllowedError"
					? "Microphone blocked. Allow access in your browser and try again."
					: "Could not start audio. Check your microphone and local LiveKit server.",
			);
		}
	}
	return (
		<div className="audio-check">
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
						onClick={() => current.current?.("Audio stopped. Microphone off.")}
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
			{active && (
				<section className="transcript" aria-label="Demo transcript">
					<strong>Demo transcript</strong>
					<small>Speech triggers scripted text. Stop clears it.</small>
					<div aria-live="polite" aria-relevant="additions text">
						{lines.length === 0 ? (
							<p>Waiting for speech…</p>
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
			{active && greeting && (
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
					key={epoch}
					code={() => access.current?.value.trim() ?? ""}
				/>
			</div>
			<audio ref={audio}>
				<track kind="captions" />
			</audio>
		</div>
	);
}

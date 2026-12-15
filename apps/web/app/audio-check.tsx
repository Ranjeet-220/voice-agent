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
import type { components, paths } from "../../../packages/api-client/schema";
import AssistantEditor from "./assistant";
import HoursEditor from "./hours";
import { createPlayback } from "./playback";
import SessionsReview from "./sessions";
import { type Caption, decodeCaption, updateCaptions } from "./transcripts";

const client = createClient<paths>();
const initial = "Start to share your microphone and hear a short test tone.";
type SessionReason = components["schemas"]["SessionEndRequest"]["reason"];
type SessionOutcome = components["schemas"]["SessionEndRequest"]["outcome"];

export default function AudioCheck({ online }: { online: boolean }) {
	const [workspace, setWorkspace] = useState("demo");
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
		let sessionId: string | undefined;
		const startedAt = performance.now();
		let answered = false;
		const timer = setTimeout(
			() => stop("Test ended. Microphone off.", "time_limit"),
			25000,
		);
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
			setListening(false);
			setSpeaking(false);
			room.removeAllListeners();
			void room.disconnect();
			setMessage(reason);
			setActive(false);
		}
		current.current = stop;
		setLines([]);
		setActive(true);
		setMessage("Connecting to the local audio server…");
		try {
			if (!output) throw new Error();
			playback = createPlayback(output, setSpeaking, () =>
				stop("Allow audio playback and try again.", "error", "failed"),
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
			room.on(RoomEvent.DataReceived, (bytes, sender, _, topic) => {
				if (
					controller.signal.aborted ||
					!sender?.isAgent ||
					(topic !== "demo.transcript.v1" && topic !== "demo.reply.v1")
				)
					return;
				const item = decodeCaption(bytes);
				if (topic === "demo.reply.v1" && item) answered = true;
				const update = topic === "demo.reply.v1" ? setReplies : setLines;
				if (item) update((lines) => updateCaptions(lines, item));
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
						answered = true;
						setMessage(
							publication.trackName === "test-tone"
								? "Test tone received. Speak, then pause to see a sample transcript."
								: "Assistant audio connected.",
						);
					}
				});
			});
			room.on(RoomEvent.TrackUnsubscribed, (track) =>
				playback?.remove(track.mediaStreamTrack),
			);
			setMessage("Allow microphone access to continue.");
			mic = await createLocalAudioTrack();
			if (controller.signal.aborted) {
				mic.stop();
				return;
			}
			mic.mediaStreamTrack.onended = () =>
				stop("Microphone disconnected.", "hangup");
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
				<button
					type="button"
					className="stop"
					onClick={() =>
						current.current?.("Audio stopped. Microphone off.", "hangup")
					}
				>
					Stop
				</button>
			) : (
				<button type="button" disabled={!online} onClick={start}>
					Start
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

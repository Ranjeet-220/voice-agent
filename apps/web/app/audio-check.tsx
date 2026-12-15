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
import HoursEditor from "./hours";
import { createPlayback } from "./playback";
import { type Caption, decodeCaption, updateCaptions } from "./transcripts";

const client = createClient<paths>();
const initial = "Start to share your microphone and hear a short test tone.";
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
	const current = useRef<null | ((reason: string) => void)>(null);
	useEffect(() => {
		const cleanup = () => current.current?.("Audio stopped.");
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
		const room = new Room();
		const output = audio.current;
		const controller = new AbortController();
		let playback: ReturnType<typeof createPlayback> | undefined;
		let mic: LocalAudioTrack | undefined;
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
				stop("Allow audio playback and try again."),
			);
			const { data, response } = await client.POST(
				"/workspaces/{workspace}/room-grants",
				{
					params: { path: { workspace } },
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
				);
				return;
			}
			setGreeting(data.greeting);
			room.on(RoomEvent.Disconnected, () =>
				stop("Disconnected. Microphone off."),
			);
			room.on(RoomEvent.DataReceived, (bytes, sender, _, topic) => {
				if (
					controller.signal.aborted ||
					!sender?.isAgent ||
					(topic !== "demo.transcript.v1" && topic !== "demo.reply.v1")
				)
					return;
				const item = decodeCaption(bytes);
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
					if (started && !controller.signal.aborted)
						setMessage(
							publication.trackName === "test-tone"
								? "Test tone received. Speak, then pause to see a sample transcript."
								: "Assistant audio connected.",
						);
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
					onClick={() => current.current?.("Audio stopped. Microphone off.")}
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
			</div>
			<audio ref={audio}>
				<track kind="captions" />
			</audio>
		</div>
	);
}

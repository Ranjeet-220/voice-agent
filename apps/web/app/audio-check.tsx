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

const client = createClient<paths>();
const initial = "Start to share your microphone and hear a short test tone.";
export default function AudioCheck({ online }: { online: boolean }) {
	const [active, setActive] = useState(false);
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
		let mic: LocalAudioTrack | undefined;
		const timer = setTimeout(() => stop("Test ended. Microphone off."), 25000);
		function stop(reason: string) {
			if (current.current !== stop) return;
			current.current = null;
			clearTimeout(timer);
			controller.abort();
			mic?.stop();
			if (output) {
				output.pause();
				output.srcObject = null;
			}
			room.removeAllListeners();
			void room.disconnect();
			setMessage(reason);
			setActive(false);
		}
		current.current = stop;
		setActive(true);
		setMessage("Connecting to the local audio server…");
		try {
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
			room.on(RoomEvent.Disconnected, () =>
				stop("Disconnected. Microphone off."),
			);
			room.on(RoomEvent.TrackSubscribed, (track) => {
				if (
					!output ||
					track.kind !== Track.Kind.Audio ||
					controller.signal.aborted
				)
					return;
				track.attach(output);
				void output
					.play()
					.then(() => {
						if (!controller.signal.aborted)
							setMessage(
								"Test tone received. Select Stop to turn off the microphone.",
							);
					})
					.catch(() => stop("Allow audio playback and try again."));
			});
			await room.connect("ws://127.0.0.1:7880", data.token);
			if (controller.signal.aborted) {
				await room.disconnect();
				return;
			}
			setMessage("Allow microphone access to continue.");
			mic = await createLocalAudioTrack();
			if (controller.signal.aborted) {
				mic.stop();
				return;
			}
			mic.mediaStreamTrack.onended = () => stop("Microphone disconnected.");
			setMessage("Microphone on. Waiting for the test tone…");
			await room.localParticipant.publishTrack(mic, {
				source: Track.Source.Microphone,
			});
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
			<p aria-live="polite">{message}</p>
			<audio ref={audio} autoPlay>
				<track kind="captions" />
			</audio>
		</div>
	);
}

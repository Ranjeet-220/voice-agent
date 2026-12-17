"use client";

import { useCallback, useEffect, useState } from "react";
import AudioCheck from "./audio-check";
import OwnerPilot from "./owner-pilot";

type Status = "checking" | "online" | "offline";
const copy = {
	checking: ["Checking API…", "Waiting for a response from the local server."],
	online: ["API connected", "The web app can reach your local FastAPI server."],
	offline: [
		"API offline",
		"Start the FastAPI server on port 8000, then check again.",
	],
};

function Signal() {
	return (
		<svg className="signal" viewBox="0 0 480 114" aria-hidden="true">
			{Array.from({ length: 95 }, (_, i) => {
				const x = 5 * i + 5;
				const distance = Math.abs(i - 47);
				const height =
					1 +
					Math.exp(-((distance / 22) ** 2)) * (9 + 40 * Math.cos(i * 1.7) ** 2);
				return (
					<path
						key={x}
						d={`M${x} ${57 - height} V${57 + height}`}
						stroke="currentColor"
						strokeWidth="2.6"
						strokeLinecap="round"
						opacity={1 - distance / 64}
					/>
				);
			})}
		</svg>
	);
}

export default function Page() {
	const [status, setStatus] = useState<Status>("checking");
	const [last, setLast] = useState("");
	const [mode, setMode] = useState<"demo" | "pilot">();
	const check = useCallback(async (signal?: AbortSignal) => {
		setStatus("checking");
		let online = false;
		try {
			const result = await fetch("/api/health", { cache: "no-store", signal });
			const received = result.headers.get("X-Voice-Access-Mode");
			online =
				result.status === 204 && (received === "pilot" || received === "demo");
			if (
				!signal?.aborted &&
				(received === "pilot" || received === "demo") &&
				online
			)
				setMode(received);
		} catch {
			/* The web server may also be offline. */
		}
		if (signal?.aborted) return;
		setLast(new Date().toLocaleTimeString());
		setStatus(online ? "online" : "offline");
	}, []);
	useEffect(() => {
		const controller = new AbortController();
		void check(controller.signal);
		return () => controller.abort();
	}, [check]);
	if (mode === "pilot")
		return (
			<OwnerPilot online={status === "online"} onRetry={() => void check()} />
		);
	return (
		<main>
			<header>
				<svg width="34" height="34" viewBox="0 0 34 34" aria-hidden="true">
					<rect width="34" height="34" rx="10" fill="#163e34" />
					<path
						d="M9 15v4m4-9v14m4-18v22m4-16v10m4-8v6"
						stroke="#92f5bf"
						strokeWidth="2.3"
						strokeLinecap="round"
					/>
				</svg>
				Voice Agent
			</header>
			<section data-status={status}>
				<div className="top">
					<span>Connection check</span>
					<span className="tag">Local</span>
				</div>
				<Signal />
				<div role="status">
					<h1>{copy[status][0]}</h1>
					<p>{copy[status][1]}</p>
				</div>
				{mode === "demo" && <AudioCheck online={status === "online"} />}
				<footer>
					<small>{last ? `Last checked ${last}` : "Checking now…"}</small>
					<button
						type="button"
						onClick={() => void check()}
						disabled={status === "checking"}
					>
						<svg
							width="16"
							height="16"
							viewBox="0 0 24 24"
							fill="none"
							stroke="currentColor"
							strokeWidth="2"
							aria-hidden="true"
						>
							<path d="M20 11a8 8 0 1 0-2 6M20 4v7h-7" />
						</svg>
						Check again
					</button>
				</footer>
			</section>
		</main>
	);
}

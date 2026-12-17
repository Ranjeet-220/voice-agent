"use client";

import { useEffect, useRef, useState } from "react";

export default function CallerLink({ workspace }: { workspace: string }) {
	const [url, setUrl] = useState("");
	const [state, setState] = useState("");
	const [busy, setBusy] = useState(false);
	const pending = useRef<AbortController | null>(null);
	useEffect(() => () => pending.current?.abort(), []);

	async function createLink() {
		if (pending.current) return;
		const controller = new AbortController();
		pending.current = controller;
		setBusy(true);
		setState("");
		setUrl("");
		try {
			const result = await fetch(
				`/workspaces/${encodeURIComponent(workspace)}/caller-link`,
				{
					method: "POST",
					cache: "no-store",
					signal: controller.signal,
				},
			);
			if (!result.ok) {
				setState(
					result.status === 401
						? "Your session expired. Sign in again."
						: "Could not create a caller link.",
				);
				return;
			}
			const { token } = (await result.json()) as { token: string };
			if (typeof token !== "string") throw new Error();
			setUrl(`${window.location.origin}/call#${encodeURIComponent(token)}`);
			setState(
				"New caller link created. The previous link no longer starts calls.",
			);
		} catch {
			if (!controller.signal.aborted)
				setState("Could not create a caller link.");
		} finally {
			pending.current = null;
			if (!controller.signal.aborted) setBusy(false);
		}
	}

	async function copyLink() {
		try {
			await navigator.clipboard.writeText(url);
			setState("Caller link copied.");
		} catch {
			setState("Copy the link from the field below.");
		}
	}

	return (
		<div className="transcript">
			<strong>Caller access</strong>
			<p>
				Links expire after one hour. Anyone with the link can start a call, but
				cannot open your dashboard. Creating a new link revokes the old one.
			</p>
			<button type="button" onClick={createLink} disabled={busy}>
				Create new caller link
			</button>
			{url && (
				<>
					<label htmlFor="caller-link">Caller link</label>
					<input id="caller-link" value={url} readOnly />
					<button type="button" onClick={copyLink}>
						Copy link
					</button>
				</>
			)}
			<p role="status">{state}</p>
		</div>
	);
}

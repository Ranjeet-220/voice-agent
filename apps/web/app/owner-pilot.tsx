"use client";

import {
	type FormEvent,
	useCallback,
	useEffect,
	useRef,
	useState,
} from "react";
import AudioCheck from "./audio-check";

type Owner = { workspaces: string[] };

export default function OwnerPilot({
	online,
	onRetry,
}: {
	online: boolean;
	onRetry: () => void;
}) {
	const [owner, setOwner] = useState<Owner | null>();
	const [busy, setBusy] = useState(false);
	const [status, setStatus] = useState("");
	const revision = useRef(0);

	const refresh = useCallback(async (signal?: AbortSignal) => {
		const request = ++revision.current;
		const fresh = () => request === revision.current && !signal?.aborted;
		try {
			const result = await fetch("/auth/me", { cache: "no-store", signal });
			if (result.status === 401 && fresh()) {
				setOwner(null);
			} else if (result.ok) {
				const data = (await result.json()) as Owner;
				if (fresh()) setOwner(data);
			} else if (fresh()) {
				setStatus("Sign-in is temporarily unavailable.");
				setOwner(null);
			}
		} catch {
			if (fresh()) {
				setStatus("Could not check your session. Try again.");
				setOwner(null);
			}
		}
	}, []);

	useEffect(() => {
		const controller = new AbortController();
		const check = () => void refresh(controller.signal);
		check();
		window.addEventListener("focus", check);
		const timer = window.setInterval(check, 60000);
		return () => {
			controller.abort();
			clearInterval(timer);
			window.removeEventListener("focus", check);
		};
	}, [refresh]);

	async function signIn(event: FormEvent<HTMLFormElement>) {
		event.preventDefault();
		if (busy) return;
		const form = event.currentTarget;
		const data = new FormData(form);
		setBusy(true);
		setStatus("");
		try {
			const result = await fetch("/auth/login", {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({
					username: String(data.get("username") ?? ""),
					password: String(data.get("password") ?? ""),
				}),
				cache: "no-store",
			});
			if (!result.ok) {
				setStatus(
					result.status === 401
						? "Check your username and password."
						: result.status === 429
							? "Too many attempts. Try again later."
							: "Could not sign in. Try again.",
				);
				return;
			}
			form.reset();
			await refresh();
		} catch {
			setStatus("Could not sign in. Try again.");
		} finally {
			setBusy(false);
		}
	}

	async function signOut() {
		if (busy) return;
		setBusy(true);
		setStatus("");
		try {
			const result = await fetch("/auth/logout", {
				method: "POST",
				cache: "no-store",
			});
			if (!result.ok) throw new Error();
			++revision.current;
			setOwner(null);
		} catch {
			setStatus("Could not sign out. Try again.");
		} finally {
			setBusy(false);
		}
	}

	return (
		<main>
			<header>Voice Agent</header>
			<section>
				<h1>{owner ? "Business dashboard" : "Owner sign-in"}</h1>
				{!online && (
					<button type="button" onClick={onRetry}>
						Retry connection
					</button>
				)}
				{owner === undefined ? (
					<p aria-live="polite">Checking your session.</p>
				) : owner ? (
					<>
						<button type="button" onClick={signOut} disabled={busy}>
							Sign out
						</button>
						{owner.workspaces.length ? (
							<AudioCheck
								key={JSON.stringify(owner.workspaces)}
								online={online}
								audience={{ kind: "owner", workspaces: owner.workspaces }}
							/>
						) : (
							<p>No business workspace has been assigned to this account.</p>
						)}
					</>
				) : (
					<form onSubmit={signIn} className="audio-check">
						<label htmlFor="owner-username">Username</label>
						<input
							id="owner-username"
							name="username"
							autoComplete="username"
							required
						/>
						<label htmlFor="owner-password">Password</label>
						<input
							id="owner-password"
							name="password"
							type="password"
							autoComplete="current-password"
							required
						/>
						<button type="submit" disabled={busy || !online}>
							Sign in
						</button>
					</form>
				)}
				<p role="status">{status}</p>
			</section>
		</main>
	);
}

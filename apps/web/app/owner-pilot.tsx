"use client";

import {
	type FormEvent,
	useCallback,
	useEffect,
	useRef,
	useState,
} from "react";
import AudioCheck from "./audio-check";
import { PilotBrand, SignalCard } from "./pilot-chrome";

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
		<main
			className={`pilot-shell ${owner ? "pilot-dashboard" : "pilot-entry"}`}
		>
			<PilotBrand />
			{owner ? (
				<div className="pilot-dashboard-grid">
					<aside className="pilot-rail" aria-label="Dashboard sections">
						<p className="pilot-eyebrow">WORKSPACE</p>
						<strong>Owner console</strong>
						<nav aria-label="Owner console">
							<a href="#pilot-call">Test call</a>
							<a href="#pilot-access">Caller links</a>
							<a href="#pilot-hours">Business hours</a>
							<a href="#pilot-history">Conversation history</a>
						</nav>
						<p>
							Changes apply to new calls. In-progress calls keep their saved
							settings.
						</p>
						<button
							type="button"
							className="pilot-secondary"
							onClick={signOut}
							disabled={busy}
						>
							Sign out
						</button>
					</aside>
					<section className="pilot-panel pilot-console">
						<div className="pilot-panel-heading">
							<div>
								<p className="pilot-eyebrow">YOUR RECEPTIONIST</p>
								<h1>Business dashboard</h1>
								<p>
									Manage your hours, test an answer, and share a private link.
								</p>
							</div>
							<span className="pilot-badge">
								{online ? "API ready" : "API offline"}
							</span>
						</div>
						<button
							type="button"
							className="pilot-secondary pilot-mobile-signout"
							onClick={signOut}
							disabled={busy}
						>
							Sign out
						</button>
						{!online && (
							<button type="button" onClick={onRetry}>
								Retry connection
							</button>
						)}
						{owner.workspaces.length ? (
							<AudioCheck
								key={JSON.stringify(owner.workspaces)}
								online={online}
								audience={{ kind: "owner", workspaces: owner.workspaces }}
							/>
						) : (
							<p>No business workspace has been assigned to this account.</p>
						)}
						<p role="status">{status}</p>
					</section>
				</div>
			) : (
				<div className="pilot-entry-grid">
					<section className="pilot-editorial" aria-label="About Voice Agent">
						<p className="pilot-eyebrow">A BROWSER RECEPTIONIST</p>
						<h2>Good calls start with the right answer.</h2>
						<p>
							Give callers clear answers about your opening hours, in Hindi or
							Indian English.
						</p>
						<SignalCard />
					</section>
					<section className="pilot-panel pilot-login">
						<p className="pilot-eyebrow">BUSINESS ACCESS</p>
						<h1>Owner sign-in</h1>
						<p>Sign in with the account your pilot administrator provided.</p>
						{!online && (
							<button type="button" onClick={onRetry}>
								Retry connection
							</button>
						)}
						{owner === undefined ? (
							<p aria-live="polite">Checking your session.</p>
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
									{busy ? "Signing in…" : "Sign in"}
								</button>
							</form>
						)}
						<p role="status">{status}</p>
					</section>
				</div>
			)}
		</main>
	);
}

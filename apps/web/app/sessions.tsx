import createClient from "openapi-fetch";
import { useEffect, useRef, useState } from "react";
import type { components, paths } from "../../../packages/api-client/schema";

const client = createClient<paths>();
type SessionReview = components["schemas"]["SessionReview"];

function formatDuration(ms: number): string {
	if (ms < 1000) return `${ms} ms`;
	return `${(ms / 1000).toFixed(1)} s`;
}

export default function SessionsReview({
	code,
	workspace,
}: {
	code: () => string | undefined;
	workspace: string;
}) {
	const [review, setReview] = useState<SessionReview>();
	const [message, setMessage] = useState("");
	const [busy, setBusy] = useState(false);
	const current = useRef<AbortController | null>(null);
	useEffect(() => () => current.current?.abort(), []);

	async function load() {
		const access = code();
		if (access === undefined) {
			setMessage("Enter your local access code first.");
			return;
		}
		if (current.current) return;
		const controller = new AbortController();
		current.current = controller;
		setBusy(true);
		setMessage("");
		try {
			const result = await client.GET("/workspaces/{workspace}/sessions", {
				params: { path: { workspace } },
				headers: access ? { Authorization: `Bearer ${access}` } : undefined,
				signal: AbortSignal.any([
					controller.signal,
					AbortSignal.timeout(10000),
				]),
				cache: "no-store",
			});
			if (!result.data) {
				setMessage(
					result.response.status === 401
						? "Check your local access code."
						: result.response.status === 403
							? "Access denied for this workspace."
							: "Session records unavailable. Check the local API configuration.",
				);
				return;
			}
			setReview(result.data);
			setMessage("Records loaded.");
		} catch {
			setMessage("Request failed. Check the API and try again.");
		} finally {
			current.current = null;
			setBusy(false);
		}
	}

	return (
		<details className="assistant">
			<summary>Test conversations</summary>
			{review ? (
				<div className="sessions-panel">
					<section className="totals-box" aria-label="Live totals">
						<strong>Live totals</strong>
						<small>Test sessions are excluded from live totals.</small>
						<p>
							{review.live_totals.total_sessions} live sessions ·{" "}
							{formatDuration(review.live_totals.total_duration_ms)} ·{" "}
							{review.live_totals.answered_sessions} answered ·{" "}
							{review.live_totals.failed_sessions} failed
						</p>
					</section>
					<section className="sessions-list" aria-label="Test sessions">
						<strong>Test records ({review.test_sessions.length})</strong>
						{review.test_sessions.length === 0 ? (
							<p>No test conversations recorded for this workspace.</p>
						) : (
							review.test_sessions.map((item) => (
								<div key={item.id} className="session-item">
									<span>
										{formatDuration(item.duration_ms)} · {item.reason} ·{" "}
										{item.outcome}
									</span>
									<small>
										v{item.assistant_version} · {item.mode}
									</small>
								</div>
							))
						)}
					</section>
					<div className="actions">
						<button type="button" disabled={busy} onClick={load}>
							Refresh records
						</button>
					</div>
				</div>
			) : (
				<button type="button" disabled={busy} onClick={load}>
					Load records
				</button>
			)}
			<p aria-live="polite">{busy ? "Working…" : message}</p>
		</details>
	);
}

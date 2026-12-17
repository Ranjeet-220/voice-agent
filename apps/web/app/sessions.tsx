import createClient from "openapi-fetch";
import { useEffect, useRef, useState } from "react";
import type { components, paths } from "../../../packages/api-client/schema";

const client = createClient<paths>();
type SessionReview = components["schemas"]["SessionReview"];
type SessionRecord = components["schemas"]["SessionRecord"];
const outcomes = {
	answered: "Answered",
	no_speech: "No speech",
	failed: "Failed",
} as const;
const reasons = {
	hangup: "Call ended",
	silence: "Idle timeout",
	time_limit: "Time limit",
	provider_failure: "Voice provider unavailable",
	error: "Call error",
} as const;

function formatTime(seconds: number) {
	const date = new Date(seconds * 1000);
	return Number.isNaN(date.getTime()) ? "Unknown time" : date.toISOString();
}

function exportCsv(rows: SessionRecord[]) {
	function cell(value: string | number) {
		const text = String(value);
		const protectedText = /^[=+@\-\t\r\n]/.test(text) ? `'${text}` : text;
		return `"${protectedText.replaceAll('"', '""')}"`;
	}
	const headers = [
		"ended_at_utc",
		"duration_ms",
		"reason",
		"outcome",
		"assistant_version",
	];
	const lines = rows.map((row) =>
		[
			formatTime(row.ended_at),
			row.duration_ms,
			row.reason,
			row.outcome,
			row.assistant_version,
		]
			.map(cell)
			.join(","),
	);
	const url = URL.createObjectURL(
		new Blob([[headers.join(","), ...lines].join("\r\n")], {
			type: "text/csv;charset=utf-8",
		}),
	);
	const anchor = document.createElement("a");
	anchor.href = url;
	anchor.download = "voice-agent-test-calls.csv";
	anchor.click();
	window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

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
	const [filter, setFilter] = useState<"all" | SessionRecord["outcome"]>("all");
	const [sort, setSort] = useState<"newest" | "longest">("newest");
	const rows = (review?.test_sessions ?? [])
		.filter((row) => filter === "all" || row.outcome === filter)
		.sort(
			(a, b) =>
				(sort === "longest" ? b.duration_ms - a.duration_ms : 0) ||
				b.ended_at - a.ended_at,
		);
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
		// Hide previously loaded records until access is confirmed again.
		setReview(undefined);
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
			if (
				result.data.workspace !== workspace ||
				result.data.test_sessions.some(
					(row) => row.workspace !== workspace || row.mode !== "test",
				)
			) {
				setMessage("Session records unavailable for this workspace.");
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
						<div className="pilot-record-controls">
							<label>
								Outcome
								<select
									value={filter}
									onChange={(event) =>
										setFilter(event.target.value as typeof filter)
									}
								>
									<option value="all">All outcomes</option>
									<option value="answered">Answered</option>
									<option value="no_speech">No speech</option>
									<option value="failed">Failed</option>
								</select>
							</label>
							<label>
								Sort calls
								<select
									value={sort}
									onChange={(event) =>
										setSort(event.target.value as typeof sort)
									}
								>
									<option value="newest">Newest first</option>
									<option value="longest">Longest first</option>
								</select>
							</label>
						</div>
						<button
							type="button"
							className="pilot-secondary"
							disabled={!rows.length}
							onClick={() => exportCsv(rows)}
						>
							Export CSV
						</button>
						{rows.length === 0 ? (
							<p>
								{review.test_sessions.length
									? "No test calls match this filter."
									: "No test conversations recorded for this workspace."}
							</p>
						) : (
							rows.map((item) => (
								<div key={item.id} className="session-item">
									<span>
										{formatDuration(item.duration_ms)} · {reasons[item.reason]}{" "}
										· {outcomes[item.outcome]}
									</span>
									<small>
										{formatTime(item.ended_at)} · Assistant v
										{item.assistant_version}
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

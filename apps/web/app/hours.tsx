import createClient from "openapi-fetch";
import { useEffect, useRef, useState } from "react";
import type { components, paths } from "../../../packages/api-client/schema";

const client = createClient<paths>();
type BusinessHours = components["schemas"]["BusinessHours"];
type HoursUpdate = components["schemas"]["HoursUpdate"];
type DayHours = components["schemas"]["DayHours"];

const DAYS = [
	["monday", "Monday"],
	["tuesday", "Tuesday"],
	["wednesday", "Wednesday"],
	["thursday", "Thursday"],
	["friday", "Friday"],
	["saturday", "Saturday"],
	["sunday", "Sunday"],
] as const;

type DayKey = (typeof DAYS)[number][0];
type DayMode = "unset" | "open" | "closed";
type DayDraft = { mode: DayMode; opens: string; closes: string };
type DraftSchedule = Record<DayKey, DayDraft>;

function toDraft(days: BusinessHours["days"]): DraftSchedule {
	const result = {} as DraftSchedule;
	for (const [key] of DAYS) {
		const value = days[key];
		if (value === null) {
			result[key] = { mode: "closed", opens: "09:00", closes: "17:00" };
		} else if (value) {
			result[key] = { mode: "open", opens: value.opens, closes: value.closes };
		} else {
			result[key] = { mode: "unset", opens: "09:00", closes: "17:00" };
		}
	}
	return result;
}

function toPayload(draft: DraftSchedule): HoursUpdate["days"] {
	const days: Record<string, DayHours | null> = {};
	for (const [key] of DAYS) {
		const entry = draft[key];
		if (entry.mode === "closed") days[key] = null;
		else if (entry.mode === "open") {
			days[key] = { opens: entry.opens, closes: entry.closes };
		}
	}
	return days;
}

function sameDays(
	a: BusinessHours["days"] | undefined,
	b: HoursUpdate["days"],
): boolean {
	if (!a) return false;
	for (const [key] of DAYS) {
		const left = a[key];
		const right = b[key];
		if (left === undefined && right === undefined) continue;
		if (left === null && right === null) continue;
		if (
			!left ||
			!right ||
			left.opens !== right.opens ||
			left.closes !== right.closes
		)
			return false;
	}
	return true;
}

export default function HoursEditor({
	code,
	workspace,
}: {
	code: () => string | undefined;
	workspace: string;
}) {
	const [saved, setSaved] = useState<BusinessHours>();
	const [draft, setDraft] = useState<DraftSchedule>(() => toDraft({}));
	const [message, setMessage] = useState("");
	const [busy, setBusy] = useState(false);
	const current = useRef<AbortController | null>(null);
	useEffect(() => () => current.current?.abort(), []);

	const payload = toPayload(draft);
	const dirty = saved ? !sameDays(saved.days, payload) : false;
	const invalid = DAYS.some(([key]) => {
		const entry = draft[key];
		return (
			entry.mode === "open" &&
			(!entry.opens || !entry.closes || entry.opens >= entry.closes)
		);
	});

	function updateDay(key: DayKey, patch: Partial<DayDraft>) {
		setDraft((previous) => ({
			...previous,
			[key]: { ...previous[key], ...patch },
		}));
		setMessage("");
	}

	async function run(action: "load" | "save") {
		const access = code();
		if (access === undefined) {
			setMessage("Enter your local access code first.");
			return;
		}
		if (current.current) return;
		const controller = new AbortController();
		current.current = controller;
		const options = {
			params: { path: { workspace } },
			headers: access ? { Authorization: `Bearer ${access}` } : undefined,
			signal: AbortSignal.any([controller.signal, AbortSignal.timeout(10000)]),
			cache: "no-store" as const,
		};
		setBusy(true);
		setMessage("");
		try {
			const result =
				action === "load"
					? await client.GET("/workspaces/{workspace}/hours", options)
					: await client.PUT("/workspaces/{workspace}/hours", {
							...options,
							body: { days: payload },
						});
			if (!result.data) {
				setMessage(
					result.response.status === 401
						? "Check your local access code."
						: result.response.status === 403
							? "Access denied for this workspace."
							: result.response.status === 422
								? "Enter valid opening and closing times."
								: "Business hours unavailable. Check the local API configuration.",
				);
				return;
			}
			setSaved(result.data);
			setDraft(toDraft(result.data.days));
			setMessage(
				action === "save" ? "Hours saved for new sessions." : "Hours loaded.",
			);
		} catch {
			setMessage("Request failed. Check the API and try again.");
		} finally {
			current.current = null;
			setBusy(false);
		}
	}

	return (
		<details className="assistant">
			<summary>Business hours</summary>
			{saved ? (
				<fieldset disabled={busy}>
					<div className="hours-list">
						{DAYS.map(([key, label]) => {
							const entry = draft[key];
							const selectId = `hours-${workspace}-${key}`;
							return (
								<div key={key} className="hours-row">
									<label htmlFor={selectId}>{label}</label>
									<select
										id={selectId}
										aria-label={`${label} status`}
										value={entry.mode}
										onChange={(event) =>
											updateDay(key, {
												mode: event.target.value as DayMode,
											})
										}
									>
										<option value="unset">Unset</option>
										<option value="open">Open</option>
										<option value="closed">Closed</option>
									</select>
									{entry.mode === "open" && (
										<div className="hours-times">
											<input
												type="time"
												aria-label={`${label} opens`}
												value={entry.opens}
												onChange={(event) =>
													updateDay(key, { opens: event.target.value })
												}
											/>
											<span aria-hidden="true">to</span>
											<input
												type="time"
												aria-label={`${label} closes`}
												value={entry.closes}
												onChange={(event) =>
													updateDay(key, { closes: event.target.value })
												}
											/>
										</div>
									)}
								</div>
							);
						})}
					</div>
					<small>
						{invalid
							? "Opening time must be earlier than closing time."
							: dirty
								? "Unsaved changes"
								: saved.version
									? `Saved version ${saved.version}`
									: "Default hours"}
					</small>
					<div className="actions">
						<button
							type="button"
							disabled={!dirty || invalid}
							onClick={() => run("save")}
						>
							Save hours
						</button>
					</div>
				</fieldset>
			) : (
				<button type="button" disabled={busy} onClick={() => run("load")}>
					Load hours
				</button>
			)}
			<p aria-live="polite">{busy ? "Working…" : message}</p>
		</details>
	);
}

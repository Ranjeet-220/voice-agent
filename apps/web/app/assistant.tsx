import createClient from "openapi-fetch";
import { useEffect, useRef, useState } from "react";
import type { components, paths } from "../../../packages/api-client/schema";

const client = createClient<paths>();
type Assistant = components["schemas"]["Assistant"];

export default function AssistantEditor({
	code,
	workspace,
}: {
	code: () => string | undefined;
	workspace: string;
}) {
	const [saved, setSaved] = useState<Assistant>();
	const [greeting, setGreeting] = useState("");
	const [instructions, setInstructions] = useState("");
	const [message, setMessage] = useState("");
	const [preview, setPreview] = useState("");
	const [busy, setBusy] = useState(false);
	const current = useRef<AbortController | null>(null);
	useEffect(() => () => current.current?.abort(), []);
	const dirty =
		greeting !== saved?.greeting || instructions !== saved?.instructions;

	async function run(action: "load" | "save" | "preview") {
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
		setPreview("");
		try {
			if (action === "preview") {
				const result = await client.POST(
					"/workspaces/{workspace}/assistant/preview",
					{
						...options,
						parseAs: "stream",
					},
				);
				if (!result.response.ok || !result.response.body) throw new Error();
				const reader = result.response.body
					.pipeThrough(new TextDecoderStream())
					.getReader();
				while (true) {
					const chunk = await reader.read();
					if (chunk.done) break;
					setPreview((previous) => previous + chunk.value);
				}
				return;
			}
			const result =
				action === "load"
					? await client.GET("/workspaces/{workspace}/assistant", options)
					: await client.PUT("/workspaces/{workspace}/assistant", {
							...options,
							body: { greeting, instructions },
						});
			if (!result.data) {
				setMessage(
					result.response.status === 401
						? "Check your local access code."
						: result.response.status === 403
							? "Access denied for this workspace."
							: result.response.status === 422
								? "Enter a greeting and instructions."
								: "Assistant unavailable. Check the local API and access configuration.",
				);
				return;
			}
			setSaved(result.data);
			setGreeting(result.data.greeting);
			setInstructions(result.data.instructions);
			setMessage(
				action === "save" ? "Saved for new sessions." : "Settings loaded.",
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
			<summary>Assistant settings</summary>
			{saved ? (
				<fieldset disabled={busy}>
					<label htmlFor="greeting">Greeting</label>
					<textarea
						id="greeting"
						rows={2}
						maxLength={300}
						value={greeting}
						onChange={(event) => {
							setGreeting(event.target.value);
							setPreview("");
							setMessage("");
						}}
					/>
					<label htmlFor="instructions">Instructions</label>
					<textarea
						id="instructions"
						rows={4}
						maxLength={2000}
						value={instructions}
						onChange={(event) => {
							setInstructions(event.target.value);
							setPreview("");
							setMessage("");
						}}
					/>
					<small>
						{dirty
							? "Unsaved changes"
							: saved.version
								? `Saved version ${saved.version}`
								: "Default settings"}
					</small>
					<div className="actions">
						<button
							type="button"
							disabled={!dirty || !greeting.trim() || !instructions.trim()}
							onClick={() => run("save")}
						>
							Save changes
						</button>
						<button
							type="button"
							disabled={dirty}
							onClick={() => run("preview")}
						>
							Preview reply
						</button>
					</div>
					<small>
						Preview streams the saved greeting and a scripted answer about
						Sunday hours. The greeting is spoken in live speech mode. Advanced
						instructions are only used for scripted preview.
					</small>
				</fieldset>
			) : (
				<button type="button" disabled={busy} onClick={() => run("load")}>
					Load settings
				</button>
			)}
			<p aria-live="polite">{busy ? "Working…" : message}</p>
			{preview && (
				<section className="transcript" aria-label="Scripted preview">
					<strong>Assistant · Sample reply</strong>
					<p aria-live="polite">{preview}</p>
				</section>
			)}
		</details>
	);
}

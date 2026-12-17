"use client";

import { useEffect, useState } from "react";
import AudioCheck from "../audio-check";

export default function CallerPage() {
	const [token, setToken] = useState<string>();
	const [ready, setReady] = useState(false);
	useEffect(() => {
		const fragment = window.location.hash.slice(1);
		if (fragment) {
			window.history.replaceState(
				window.history.state,
				"",
				window.location.pathname,
			);
			if (/^[A-Za-z0-9_-]{32,128}$/.test(fragment)) setToken(fragment);
		}
		setReady(true);
	}, []);

	return (
		<main>
			<header>Voice Agent</header>
			<section>
				<h1>Talk to the assistant</h1>
				{!ready ? (
					<p>Checking the call link.</p>
				) : token ? (
					<>
						<p>
							Start shares your microphone for this call. Use Stop to end it.
						</p>
						<AudioCheck online audience={{ kind: "caller", token }} />
					</>
				) : (
					<p>
						Open the call link the business shared with you. If you no longer
						have it, ask them for a new one.
					</p>
				)}
			</section>
		</main>
	);
}

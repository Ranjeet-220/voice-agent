export function apiOrigin() {
	const url = new URL(process.env.VOICE_API_ORIGIN ?? "http://127.0.0.1:8000");
	if (
		!["http:", "https:"].includes(url.protocol) ||
		url.username ||
		url.password ||
		url.pathname !== "/" ||
		url.search ||
		url.hash
	) {
		throw new Error("VOICE_API_ORIGIN must be an HTTP(S) origin");
	}
	return url.origin;
}

export async function GET() {
	try {
		const result = await fetch("http://127.0.0.1:8000/health", {
			cache: "no-store",
			redirect: "error",
			signal: AbortSignal.timeout(2500),
		});
		if (result.ok && (await result.json())?.status === "ok") {
			return new Response(null, {
				status: 204,
				headers: { "Cache-Control": "no-store" },
			});
		}
	} catch {
		// A stopped or slow local API is an expected state.
	}
	return new Response(null, {
		status: 503,
		headers: { "Cache-Control": "no-store" },
	});
}

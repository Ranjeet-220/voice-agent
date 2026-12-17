import { apiOrigin } from "../../../server-api";

export async function GET() {
	try {
		const origin = apiOrigin();
		const options = {
			cache: "no-store",
			redirect: "error",
			signal: AbortSignal.timeout(2500),
		} as const;
		const [result, storage] = await Promise.all([
			fetch(`${origin}/health`, options),
			fetch(`${origin}/ready`, options),
		]);
		const mode = result.headers.get("X-Voice-Access-Mode");
		if (
			result.ok &&
			storage.ok &&
			(mode === "pilot" || mode === "demo") &&
			(await result.json())?.status === "ok"
		) {
			return new Response(null, {
				status: 204,
				headers: { "Cache-Control": "no-store", "X-Voice-Access-Mode": mode },
			});
		}
	} catch {
		// A stopped or slow API is an expected state.
	}
	return new Response(null, {
		status: 503,
		headers: { "Cache-Control": "no-store" },
	});
}

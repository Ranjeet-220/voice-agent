import type { NextConfig } from "next";

const config: NextConfig = {
	devIndicators: false,
	async rewrites() {
		return [
			{ source: "/assistant", destination: "http://127.0.0.1:8000/assistant" },
			{
				source: "/assistant/preview",
				destination: "http://127.0.0.1:8000/assistant/preview",
			},
			{ source: "/hours", destination: "http://127.0.0.1:8000/hours" },
			{ source: "/sessions", destination: "http://127.0.0.1:8000/sessions" },
			{
				source: "/room-grants",
				destination: "http://127.0.0.1:8000/room-grants",
			},
			{
				source: "/workspaces/:workspace/assistant",
				destination: "http://127.0.0.1:8000/workspaces/:workspace/assistant",
			},
			{
				source: "/workspaces/:workspace/assistant/preview",
				destination:
					"http://127.0.0.1:8000/workspaces/:workspace/assistant/preview",
			},
			{
				source: "/workspaces/:workspace/hours",
				destination: "http://127.0.0.1:8000/workspaces/:workspace/hours",
			},
			{
				source: "/workspaces/:workspace/room-grants",
				destination: "http://127.0.0.1:8000/workspaces/:workspace/room-grants",
			},
			{
				source: "/workspaces/:workspace/sessions",
				destination: "http://127.0.0.1:8000/workspaces/:workspace/sessions",
			},
			{
				source: "/workspaces/:workspace/sessions/:session_id/end",
				destination:
					"http://127.0.0.1:8000/workspaces/:workspace/sessions/:session_id/end",
			},
		];
	},
};
export default config;

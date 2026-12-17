import type { NextConfig } from "next";

import { apiOrigin } from "./server-api";

const config: NextConfig = {
	devIndicators: false,
	async rewrites() {
		const origin = apiOrigin();
		return [
			{ source: "/auth/login", destination: `${origin}/auth/login` },
			{ source: "/auth/logout", destination: `${origin}/auth/logout` },
			{ source: "/auth/me", destination: `${origin}/auth/me` },
			{
				source: "/caller/room-grants",
				destination: `${origin}/caller/room-grants`,
			},
			{
				source: "/workspaces/:workspace/caller-link",
				destination: `${origin}/workspaces/:workspace/caller-link`,
			},
			{ source: "/assistant", destination: `${origin}/assistant` },
			{
				source: "/assistant/preview",
				destination: `${origin}/assistant/preview`,
			},
			{ source: "/hours", destination: `${origin}/hours` },
			{ source: "/sessions", destination: `${origin}/sessions` },
			{
				source: "/room-grants",
				destination: `${origin}/room-grants`,
			},
			{
				source: "/workspaces/:workspace/assistant",
				destination: `${origin}/workspaces/:workspace/assistant`,
			},
			{
				source: "/workspaces/:workspace/assistant/preview",
				destination: `${origin}/workspaces/:workspace/assistant/preview`,
			},
			{
				source: "/workspaces/:workspace/hours",
				destination: `${origin}/workspaces/:workspace/hours`,
			},
			{
				source: "/workspaces/:workspace/room-grants",
				destination: `${origin}/workspaces/:workspace/room-grants`,
			},
			{
				source: "/workspaces/:workspace/sessions",
				destination: `${origin}/workspaces/:workspace/sessions`,
			},
			{
				source: "/workspaces/:workspace/sessions/:session_id/end",
				destination: `${origin}/workspaces/:workspace/sessions/:session_id/end`,
			},
		];
	},
};
export default config;

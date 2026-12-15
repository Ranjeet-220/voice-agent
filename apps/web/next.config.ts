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
			{
				source: "/room-grants",
				destination: "http://127.0.0.1:8000/room-grants",
			},
		];
	},
};
export default config;

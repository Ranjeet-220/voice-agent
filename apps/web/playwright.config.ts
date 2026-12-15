import { defineConfig } from "@playwright/test";

export default defineConfig({
	testDir: "./tests",
	workers: 1,
	use: {
		baseURL: "http://127.0.0.1:41327",
		channel: "chrome",
		launchOptions: {
			args: [
				"--use-fake-device-for-media-stream",
				"--use-fake-ui-for-media-stream",
				"--mute-audio",
			],
		},
	},
	webServer: {
		command: "npm run start -- -p 41327",
		url: "http://127.0.0.1:41327",
		timeout: 60000,
	},
});

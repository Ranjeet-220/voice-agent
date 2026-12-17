import "./style.css";
import "./pilot.css";
import type { Metadata } from "next";
import type { ReactNode } from "react";

export const metadata: Metadata = {
	title: "Browser receptionist · Voice Agent",
	description: "An invite-only voice receptionist for business opening hours.",
};

export default function Layout({ children }: { children: ReactNode }) {
	return (
		<html lang="en">
			<body>{children}</body>
		</html>
	);
}

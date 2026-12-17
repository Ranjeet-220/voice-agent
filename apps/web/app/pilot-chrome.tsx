export function PilotBrand({ caller = false }: { caller?: boolean }) {
	return (
		<header className="pilot-brand">
			<div className="pilot-wordmark">
				<span className="pilot-logo" aria-hidden="true">
					<svg
						aria-hidden="true"
						viewBox="0 0 24 24"
						width="22"
						height="22"
						fill="none"
					>
						<path
							d="M4 10v4m4-7v10m4-14v18m4-14v10m4-7v4"
							stroke="currentColor"
							strokeWidth="1.75"
							strokeLinecap="round"
						/>
					</svg>
				</span>
				<span>Voice Agent</span>
			</div>
			<span className="pilot-badge">
				{caller ? "Private call" : "Private pilot"}
			</span>
		</header>
	);
}

export function SignalCard() {
	return (
		<div className="pilot-signal" aria-hidden="true">
			<svg
				aria-hidden="true"
				viewBox="0 0 320 128"
				preserveAspectRatio="xMidYMid meet"
			>
				<path
					d="M0 32h320M0 64h320M0 96h320M40 0v128M80 0v128M120 0v128M160 0v128M200 0v128M240 0v128M280 0v128"
					fill="none"
					stroke="#ffffff"
					strokeOpacity=".10"
				/>
				<path
					d="M0 64h26l12-11 13 22 13-36 15 57 15-62 13 48 13-32 12 24 12-43 13 68 15-84 15 94 13-66 12 38 12-57 14 83 13-66 12 34 12-21 12 37 11-29h11"
					fill="none"
					stroke="#c1b6ff"
					strokeWidth="3"
					strokeLinecap="round"
					strokeLinejoin="round"
				/>
			</svg>
		</div>
	);
}

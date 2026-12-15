export type Caption = {
	segment: number;
	revision: number;
	text: string;
	final: boolean;
};

export type ControlAction = "interrupt" | "resume";

export type ControlEvent = {
	action: ControlAction | "answered";
	segment?: number;
};

export function decodeControlEvent(bytes: Uint8Array): ControlEvent | null {
	if (bytes.length > 4096) return null;
	try {
		const item = JSON.parse(
			new TextDecoder("utf-8", { fatal: true }).decode(bytes),
		);
		const segment =
			Number.isSafeInteger(item?.segment) && item.segment >= 1
				? (item.segment as number)
				: undefined;
		if (item?.type === "interrupt" || item?.interrupted === true) {
			return segment !== undefined
				? { action: "interrupt", segment }
				: { action: "interrupt" };
		}
		if (item?.type === "resume") {
			return segment !== undefined
				? { action: "resume", segment }
				: { action: "resume" };
		}
		if (item?.type === "answered") {
			return segment !== undefined
				? { action: "answered", segment }
				: { action: "answered" };
		}
		return null;
	} catch {
		return null;
	}
}

export function decodeControl(bytes: Uint8Array): ControlAction | null {
	const event = decodeControlEvent(bytes);
	if (!event || event.action === "answered") return null;
	return event.action;
}

export function decodeCaption(bytes: Uint8Array): Caption | null {
	if (bytes.length > 15000) return null;
	try {
		const item = JSON.parse(
			new TextDecoder("utf-8", { fatal: true }).decode(bytes),
		);
		if (
			!Number.isSafeInteger(item?.segment) ||
			item.segment < 1 ||
			!Number.isSafeInteger(item.revision) ||
			item.revision < 1 ||
			typeof item.final !== "boolean" ||
			typeof item.text !== "string" ||
			!item.text.trim()
		)
			return null;
		return {
			segment: item.segment,
			revision: item.revision,
			text: item.text.trim(),
			final: item.final,
		};
	} catch {
		return null;
	}
}

export function updateCaptions(lines: Caption[], next: Caption): Caption[] {
	const last = lines.at(-1);
	if (!last) return [next];
	if (next.revision <= last.revision || next.segment < last.segment)
		return lines;
	if (next.segment === last.segment) {
		return last.final ? lines : [...lines.slice(0, -1), next];
	}
	return [...lines.filter((line) => line.final), next];
}

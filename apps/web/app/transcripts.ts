export type Caption = {
	segment: number;
	revision: number;
	text: string;
	final: boolean;
};

export type ControlAction = "interrupt" | "resume";

export function decodeControl(bytes: Uint8Array): ControlAction | null {
	if (bytes.length > 4096) return null;
	try {
		const item = JSON.parse(
			new TextDecoder("utf-8", { fatal: true }).decode(bytes),
		);
		if (item?.type === "interrupt" || item?.interrupted === true) {
			return "interrupt";
		}
		if (item?.type === "resume") {
			return "resume";
		}
		return null;
	} catch {
		return null;
	}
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

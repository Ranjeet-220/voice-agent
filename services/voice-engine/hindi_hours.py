"""Resolve Hindi weekday names and render only the room's approved facts."""

import re
from datetime import time

from business_hours import ASK_DAY, DAYS, UNKNOWN, HoursConversation

NAMES = ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार")
ALIASES = dict(zip(NAMES, DAYS, strict=True))
for forms in (
    ("somvar", "mangalvar", "budhvar", "guruvar", "shukravar", "shanivar", "ravivar"),
    ("somwar", "mangalwar", "budhwar", "guruwar", "shukrawar", "shaniwar", "raviwar"),
    ("मंडे", "ट्यूज़डे", "वेडनेसडे", "थर्सडे", "फ्राइडे", "सैटरडे", "संडे"),
):
    ALIASES.update(zip(forms, DAYS, strict=True))
ALIASES.update(
    {
        "बृहस्पतिवार": "thursday",
        "गुरूवार": "thursday",
        "इतवार": "sunday",
        "सन्डे": "sunday",
        "आज": "today",
        "aaj": "today",
    }
)
MARKERS = {
    "kya",
    "aap",
    "kab",
    "baje",
    "khula",
    "khule",
    "khulta",
    "bandh",
    "hai",
    "hain",
    "namaste",
    "dhanyavaad",
    "kal",
    "parso",
    "parson",
}
GREETING = "Hello! Which day's opening hours can I check for you?"
THANKS = "You're welcome!"
RESPONSES = {
    ASK_DAY: "आप किस दिन का समय जानना चाहते हैं? कृपया दिन का नाम बताइए।",
    UNKNOWN: "मेरे पास इसकी पक्की जानकारी नहीं है। मैं खुलने और बंद होने का समय बता सकती हूँ।",
    GREETING: "नमस्ते! आप किस दिन का समय जानना चाहते हैं?",
    THANKS: "आपका स्वागत है।",
}


def tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9'\u0900-\u0963]+", text.casefold())


def is_hindi(text: str) -> bool:
    return bool(
        re.search("[अ-ह]", text)
        or any(w in MARKERS or w in ALIASES for w in tokens(text))
    )


def clock(value: time) -> str:
    h = value.hour
    period = (
        "रात" if h < 5 or h >= 20 else "सुबह" if h < 12 else "दोपहर" if h < 16 else "शाम"
    )
    minutes = f" {value.minute} मिनट" if value.minute else ""
    return f"{period} {h % 12 or 12} बजे{minutes}"


def render(hours: HoursConversation, answer: str, day: str | None) -> str:
    if day is None:
        return RESPONSES.get(answer, RESPONSES[UNKNOWN])
    label = NAMES[DAYS.index(day)]
    if day not in hours.approved.days:
        return f"{label} के समय की पुष्टि नहीं हुई है। किसी और दिन का समय बताऊँ?"
    interval = hours.approved.days[day]
    if interval is None:
        return f"{label} को हम बंद रहते हैं।"
    return (
        f"{label} को हम {clock(interval.opens)} से {clock(interval.closes)} तक खुले रहते हैं।"
    )

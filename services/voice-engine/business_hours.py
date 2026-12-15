"""Answer routine hours questions from one server-authorized schedule."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import time
from types import MappingProxyType

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
DAY_FORMS = {form: day for day in DAYS for form in (day, f"{day}s", f"{day}'s")}
ASK_DAY = "Which day would you like to check?"
UNKNOWN = (
    "I don't have that information. Would you like to check our regular opening hours?"
)


@dataclass(frozen=True, slots=True)
class AssistantVersion:
    organization: str
    assistant: str
    version: str

    def __post_init__(self) -> None:
        if not all(
            value.strip() for value in (self.organization, self.assistant, self.version)
        ):
            raise ValueError("Missing session scope")


@dataclass(frozen=True, slots=True)
class OpenHours:
    opens: time
    closes: time

    def __post_init__(self) -> None:
        for value in (self.opens, self.closes):
            if value.tzinfo is not None or value.second or value.microsecond:
                raise ValueError("Expected local times at minute precision")
        if self.opens >= self.closes:
            raise ValueError("Expected a same-day opening interval")


def _clock(value: time) -> str:
    minutes = f":{value.minute:02}" if value.minute else ""
    return f"{value.hour % 12 or 12}{minutes} {'am' if value.hour < 12 else 'pm'}"


@dataclass(frozen=True, slots=True)
class ApprovedHours:
    scope: AssistantVersion
    # None means explicitly closed. Missing days have no approved answer.
    days: Mapping[str, OpenHours | None] = field(repr=False)

    def __post_init__(self) -> None:
        snapshot = dict(self.days)
        for day, hours in snapshot.items():
            if day not in DAYS or (
                hours is not None and not isinstance(hours, OpenHours)
            ):
                raise ValueError("Invalid schedule entry")
        object.__setattr__(self, "days", MappingProxyType(snapshot))


@dataclass(frozen=True, slots=True)
class HoursConversation:
    """Bind trusted server results once. Caller text can never select a business."""

    authorized: AssistantVersion
    approved: ApprovedHours

    def __post_init__(self) -> None:
        if self.authorized != self.approved.scope:
            raise PermissionError(
                "Schedule does not match the authorized assistant version"
            )

    async def reply(self, question: str, emit: Callable[[str], None]) -> None:
        normalized = question.replace("\u2019", "'").replace("\u2018", "'").casefold()
        words = re.findall(r"[\w']+", normalized)
        days = [DAY_FORMS[word] for word in words if word in DAY_FORMS]
        if len(set(days)) > 1:
            emit(ASK_DAY)
            return
        phrase = " ".join("day" if word in DAY_FORMS else word for word in words)
        for prefix in ("actually ", "sorry ", "excuse me ", "hi ", "hello ", "hey "):
            if phrase.startswith(prefix):
                phrase = phrase.removeprefix(prefix)
                break
        for prefix in (
            "can you please tell me ",
            "could you please tell me ",
            "would you please tell me ",
            "can you tell me ",
            "could you tell me ",
            "would you tell me ",
            "can you let me know ",
            "could you let me know ",
            "please tell me ",
            "tell me ",
            "let me know ",
            "do you know ",
        ):
            if phrase.startswith(prefix):
                phrase = phrase.removeprefix(prefix)
                break
        for suffix in (" thank you", " thanks", " please"):
            if phrase.endswith(suffix):
                phrase = phrase.removesuffix(suffix)
        if not days:
            emit(
                ASK_DAY
                if re.search(r"\b(hours|open|close|closed)\b", phrase)
                else UNKNOWN
            )
            return
        # Accept only ordinary weekly hours requests. Dates, exceptions and
        # unrelated subjects must not silently receive the regular schedule.
        if not re.fullmatch(
            r"(?:(?:and|what about|how about|on) )?day"
            r"|(?:when|what time) (?:do|are) you (?:open|close|open and close|closed)(?: on)? day"
            r"|(?:when|what time) you (?:open|close|open and close)(?: on)? day"
            r"|do you (?:open|close)(?: on)? day"
            r"|will you be (?:open|closed)(?: on)? day"
            r"|(?:can|could|may) i (?:visit|drop by|come in)(?: on)? day"
            r"|(?:are you(?: guys)?|is it|is (?:your|the) (?:clinic|office|shop|store)) (?:open|closed)(?: on)? day"
            r"|(?:what are )?(?:your |the )?(?:working hours|timings) (?:on |for )?day"
            r"|(?:if|whether) you(?:'re| are) (?:open|closed)(?: on)? day"
            r"|(?:what(?:'s| is| are) )?(?:your |the )?(?:(?:opening|business) )?hours (?:(?:for|on) )?day"
            r"|(?:what(?:'s| is| are) )?(?:your |the )?day (?:(?:opening|business) )?hours",
            phrase,
        ):
            emit(UNKNOWN)
            return
        emit(self.answer_for_day(days[0]))

    def answer_for_day(self, day: str) -> str:
        """Render only a validated weekday from this room's pinned schedule."""
        if day not in DAYS:
            raise ValueError("Invalid weekday")
        label = day.title()
        if day not in self.approved.days:
            return f"I don't have confirmed hours for {label}. Which other day can I check?"
        hours = self.approved.days[day]
        if hours is None:
            return f"We're closed on {label}."
        return f"On {label}, we're open from {_clock(hours.opens)} to {_clock(hours.closes)}."

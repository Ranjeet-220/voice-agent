"""Answer routine hours questions from one server-authorized schedule."""

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import time
from types import MappingProxyType

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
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
        words = re.findall(r"[\w']+", question.casefold())
        days = [word for word in words if word in DAYS]
        if len(days) > 1:
            emit(ASK_DAY)
            return
        phrase = " ".join("day" if word in DAYS else word for word in words)
        phrase = phrase.removeprefix("actually ").removesuffix(" please")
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
            r"|(?:when do you|what time do you) (?:open|close) (?:on )?day"
            r"|are you (?:open|closed) (?:on )?day"
            r"|(?:what are (?:your|the) )?(?:opening |business )?hours (?:for |on )?day"
            r"|(?:what are (?:your|the) )?day (?:opening )?hours",
            phrase,
        ):
            emit(UNKNOWN)
            return
        day = days[0]
        label = day.title()
        if day not in self.approved.days:
            emit(
                f"I don't have confirmed hours for {label}. Which other day can I check?"
            )
            return
        hours = self.approved.days[day]
        if hours is None:
            emit(f"We're closed on {label}.")
        else:
            emit(
                f"On {label}, we're open from {_clock(hours.opens)} to {_clock(hours.closes)}."
            )

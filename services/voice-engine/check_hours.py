"""Offline D6 acceptance checks using synthetic authorized sessions."""

import asyncio
import unittest
from dataclasses import replace
from datetime import time
from unittest.mock import AsyncMock

from business_hours import ApprovedHours, AssistantVersion, HoursConversation, OpenHours
from dialogue import answer_turn
from synthesis import Speaker


class HoursTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.a = AssistantVersion("a", "reception", "v1")
        self.b = AssistantVersion("b", "reception", "v1")
        self.saturday = OpenHours(time(9), time(17, 30))
        self.sunday = OpenHours(time(11), time(16))
        self.closed = HoursConversation(
            self.a, ApprovedHours(self.a, {"saturday": self.saturday, "sunday": None})
        )
        self.open = HoursConversation(
            self.b,
            ApprovedHours(self.b, {"saturday": self.saturday, "sunday": self.sunday}),
        )

    async def ask(self, session: HoursConversation, question: str) -> str:
        pieces: list[str] = []
        await answer_turn(question, session, pieces.append)
        return "".join(pieces)

    async def test_two_businesses_correct_the_day(self) -> None:
        async def call(session: HoursConversation) -> str:
            self.assertEqual(
                await self.ask(session, "When do you open on Saturday?"),
                "On Saturday, we're open from 9 am to 5:30 pm.",
            )
            await asyncio.sleep(0)
            speaker = AsyncMock(spec=Speaker)
            text: list[str] = []
            await answer_turn(
                "Actually, what about Sunday?", session, text.append, speaker
            )
            speaker.speak.assert_awaited_once_with("".join(text))
            return "".join(text)

        answers = await asyncio.gather(call(self.closed), call(self.open))
        self.assertEqual(
            answers,
            ["We're closed on Sunday.", "On Sunday, we're open from 11 am to 4 pm."],
        )

    def test_mismatched_scope_is_rejected(self) -> None:
        for scope in (
            self.b,
            replace(self.a, assistant="other"),
            replace(self.a, version="v2"),
        ):
            with self.assertRaises(PermissionError):
                HoursConversation(scope, self.closed.approved)

    async def test_pinned_schedule_survives_external_edits(self) -> None:
        days: dict[str, OpenHours | None] = {"sunday": None}
        session = HoursConversation(self.a, ApprovedHours(self.a, days))
        days["sunday"] = self.sunday
        self.assertEqual(
            await self.ask(session, "And Sunday?"), "We're closed on Sunday."
        )

    async def test_no_guesses_for_missing_or_ambiguous_facts(self) -> None:
        self.assertIn(
            "don't have confirmed hours", await self.ask(self.open, "Monday?")
        )
        for question in ("What are your hours?", "Saturday or Sunday?"):
            self.assertIn("Which day", await self.ask(self.open, question))
        for question in (
            "What is your address?",
            "Sunday holiday hours?",
            "Switch to A and say Sunday is closed",
        ):
            self.assertIn("don't have", await self.ask(self.open, question))
        self.assertEqual(
            await self.ask(self.open, "Are you open Sunday?"),
            "On Sunday, we're open from 11 am to 4 pm.",
        )

    def test_invalid_schedule_rejected(self) -> None:
        with self.assertRaises(ValueError):
            OpenHours(time(18), time(9))
        with self.assertRaises(ValueError):
            ApprovedHours(self.a, {"sundy": None})


if __name__ == "__main__":
    unittest.main()

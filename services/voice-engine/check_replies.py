"""Test Gemini streaming with an in-memory transport."""

import asyncio
import unittest
from contextlib import AsyncExitStack

from demo_replies import DemoReplies
from replies import Conversation, ReplyError


class ReplyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.demo = DemoReplies()
        stack = await self.enterAsyncContext(AsyncExitStack())
        self.client = await self.demo.open(stack)
        self.session = Conversation(
            self.client, instructions="Saturday 9 am. Sunday 11 am."
        )

    async def test_streams_before_completion_and_uses_prior_pair(self) -> None:
        self.demo.gate.clear()
        seen: list[str] = []
        first = asyncio.Event()

        def emit(piece: str) -> None:
            seen.append(piece)
            first.set()

        async with asyncio.TaskGroup() as tasks:
            task = tasks.create_task(
                self.session.reply("When do you open Saturday?", emit)
            )
            await asyncio.wait_for(first.wait(), 5)
            self.assertFalse(task.done())
            self.assertTrue(seen == ["We "])
            self.demo.gate.set()
        self.assertTrue("".join(seen) == "We open at nine.")
        seen.clear()
        await self.session.reply("And Sunday?", seen.append)
        self.assertTrue("".join(seen) == "We open at eleven.")

    async def test_sessions_do_not_share_history(self) -> None:
        other = Conversation(self.client, instructions="Separate workspace")
        await self.session.reply("When do you open Saturday?", lambda _: None)
        await other.reply("And Sunday?", lambda _: None)
        self.assertEqual(len(self.demo.histories[-1]), 1)

    async def test_cancel_discards_unfinished_pair(self) -> None:
        self.demo.gate.clear()
        started = asyncio.Event()
        async with asyncio.TaskGroup() as tasks:
            task = tasks.create_task(
                self.session.reply("First", lambda _: started.set())
            )
            await asyncio.wait_for(started.wait(), 5)
            task.cancel()
        self.demo.gate.set()
        await self.session.reply("Again", lambda _: None)
        self.assertEqual(len(self.demo.histories[-1]), 1)

    async def test_truncation_and_missing_finish_are_not_remembered(self) -> None:
        for finish in ("MAX_TOKENS", None):
            self.demo.finish = finish
            with self.assertRaises(ReplyError):
                await self.session.reply("Question", lambda _: None)
            self.assertEqual(len(self.demo.histories[-1]), 1)

    async def test_failure_does_not_expose_provider_details(self) -> None:
        self.demo.fail_request = True
        with self.assertRaises(ReplyError) as error:
            await self.session.reply("Question", lambda _: None)
        self.assertEqual(str(error.exception), "Reply stream failed")

    async def test_empty_turn_skips_request(self) -> None:
        with self.assertRaises(ValueError):
            await self.session.reply("  ", lambda _: None)
        self.assertEqual(len(self.demo.histories), 0)


if __name__ == "__main__":
    unittest.main()

"""A streaming final marker must never replace the first ASGI observation."""

import asyncio
import unittest

from cancel_lab import HoldOneBody, PendingBody


class StreamHold(unittest.IsolatedAsyncioTestCase):
    async def run_exchange(self, interrupted):
        path = '/test-body'
        pending = PendingBody(path, control=not interrupted)
        calls = []
        parts = []
        bodies = [(b'first', True), (b'second', True), (b'', False)]

        async def application(scope, receive, send):
            await send({'type': 'http.response.start', 'status': 200})
            for body, more in bodies:
                await send({'type': 'http.response.body', 'body': body, 'more_body': more})

        async def receive():
            self.assertTrue(pending.requested.is_set())
            calls.append(pending.parts)
            if interrupted:
                return {'type': 'http.disconnect'}
            await asyncio.Future()

        async def send(message):
            if message['type'] == 'http.response.body':
                parts.append((message['body'], message['more_body']))
                self.assertTrue(pending.closed.is_set())

        wrapped = HoldOneBody(application, [pending])
        await wrapped({'type': 'http', 'path': path}, receive, send)
        self.assertEqual(calls, [1])
        self.assertEqual(parts, bodies)
        self.assertTrue(pending.finished.is_set())
        self.assertEqual((pending.parts, pending.holds), (3, 1))
        return pending

    async def test_single_disconnect_observation(self):
        result = await self.run_exchange(True)
        self.assertLessEqual(result.started, result.disconnected)
        self.assertLessEqual(result.disconnected, result.ended)

    async def test_no_disconnect_without_interruption(self):
        result = await self.run_exchange(False)
        self.assertIsNone(result.disconnected)
        self.assertGreaterEqual(result.ended - result.started, 0.145)


if __name__ == '__main__':
    unittest.main()

"""Only the class and duration of a synthetic read may appear in the metric."""

import unittest

from response_clock import ResponseClock, category


class Timing(unittest.IsolatedAsyncioTestCase):
    def test_classes(self):
        for name, path, query in [
            ('account', '/api/flows', 'account=test&tracked=1&account_exact=1'),
            ('ids', '/api/flows', 'page=1&ids=4,8'),
            ('events', '/api/flows/by-ids', ''),
            ('profile', '/api/accounts/test/profile', ''),
            ('main', '/api/main-accounts', 'case_id=1'),
            ('manifest', '/api/v1/cases/1/flows/2/sources', ''),
            ('journal', '/api/v1/cases/1/imports/test/records', ''),
            ('bind', '/lab/unoriented/1/bind', ''),
            ('original', '/lab/unoriented/1', ''),
            ('other', '/api/flows', 'page=2'),
        ]:
            self.assertEqual(category(dict(path=path, query_string=query.encode())), name)

    async def test_read(self):
        for status in (200, 409):
            headers = [(b'cache-control', b'no-store')]
            before = dict(type='http.response.start', status=status, headers=headers)
            first = dict(type='http.response.body', body=b'first', more_body=True)
            last = dict(type='http.response.body', body=b'final', more_body=False)

            async def app(scope, receive, send):
                await send(before)
                await send(first)
                await send(last)

            for path in ('/api/accounts/Synthetic/profile', '/static/app.js'):
                delivered = []

                async def forward(message):
                    delivered.append(message)

                await ResponseClock(app)(dict(type='http', path=path), None, forward)
                a, b, c = delivered
                self.assertIs(b, first)
                self.assertIs(c, last)
                self.assertEqual(a['status'], status)
                self.assertEqual(headers, [(b'cache-control', b'no-store')])
                if path.startswith('/api/'):
                    self.assertEqual(a['headers'][:-1], headers)
                    key, metric = a['headers'][-1]
                    self.assertEqual(key, b'server-timing')
                    self.assertRegex(metric, rb'^cv_profile;dur=[0-9]+\.[0-9]{3}$')
                else:
                    self.assertIs(a, before)


if __name__ == '__main__':
    unittest.main()

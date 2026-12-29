"""Server-Timing for synthetic drawer trials. Do not record request identities."""

import time


def category(scope):
    path = scope['path']
    if path == '/api/flows':
        keys = {p.split(b'=', 1)[0] for p in scope.get('query_string', b'').split(b'&')}
        if b'ids' in keys:
            return 'ids'
        if {b'account_exact', b'account', b'tracked'} <= keys:
            return 'account'
    if path == '/api/flows/by-ids':
        return 'events'
    if path == '/api/main-accounts':
        return 'main'
    if path.startswith('/api/accounts/') and path.endswith('/profile'):
        return 'profile'
    if path.startswith('/api/v1/cases/') and path.endswith('/sources'):
        return 'manifest'
    if path.startswith('/api/v1/cases/') and path.endswith('/records'):
        return 'journal'
    if path.startswith('/lab/unoriented/'):
        return 'bind' if path.endswith('/bind') else 'original'
    return 'other'


class ResponseClock:
    """Measure ASGI entry up to response headers, leaving the body untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or not scope['path'].startswith(('/api/', '/lab/unoriented/')):
            return await self.app(scope, receive, send)
        start = time.perf_counter()
        name = category(scope)

        async def timestamp(message):
            if message['type'] == 'http.response.start':
                ms = (time.perf_counter() - start) * 1000
                metric = f'cv_{name};dur={ms:.3f}'.encode('ascii')
                message = {**message, 'headers': [*message.get('headers', []), (b'server-timing', metric)]}
            await send(message)

        return await self.app(scope, receive, timestamp)

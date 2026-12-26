"""Bounded provider SSE framing independent of the response protocol."""


class SSELimitError(ValueError):
    pass


def sse_payloads(chunks, *, limit=4 * 1024 * 1024):
    pending = bytearray()
    data = []
    received = 0
    for chunk in chunks:
        received += len(chunk)
        if received > limit:
            raise SSELimitError('Provider stream exceeded its size limit.')
        pending.extend(chunk)
        cursor = 0
        while (newline := pending.find(b'\n', cursor)) != -1:
            line = bytes(pending[cursor:newline]).removesuffix(b'\r')
            cursor = newline + 1
            if line.startswith(b'data:'):
                data.append(line[5:].removeprefix(b' '))
            elif not line and data:
                yield b'\n'.join(data)
                data.clear()
        del pending[:cursor]

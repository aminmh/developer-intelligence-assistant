"""Pass the worker's published port through to the worker, which has no network of its own with an exit.

The relay copies encrypted bytes only: mutual TLS ends in the worker, and the relay holds no certificate.
"""
from __future__ import annotations

import asyncio
import contextlib

WORKER = ("analyzer-worker", 9443)
PORT = 9443
CONNECT_SECONDS = 10


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()  # the other direction may still be sending its answer


async def relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, target: tuple[str, int] = WORKER) -> None:
    upstream = None
    try:
        worker_reader, upstream = await asyncio.wait_for(asyncio.open_connection(*target), CONNECT_SECONDS)
        async with asyncio.TaskGroup() as copies:
            request = copies.create_task(_copy(reader, upstream))
            await _copy(worker_reader, writer)
            request.cancel()  # the worker closed, so do not wait for a caller that may be gone
    except* (OSError, TimeoutError):
        pass  # a dropped connection or a stopped worker: the caller sees its connection close
    finally:
        for stream in (upstream, writer):
            if stream is not None:
                stream.close()
                with contextlib.suppress(OSError):
                    await stream.wait_closed()


async def main() -> None:
    server = await asyncio.start_server(relay, "0.0.0.0", PORT)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main())

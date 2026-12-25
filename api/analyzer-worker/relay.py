"""Pass a published port through to a service that has no network of its own with an exit.

Usage: relay.py LISTEN_PORT HOST:PORT. It copies bytes to that one service only and holds no certificate; the
worker's mutual TLS ends in the worker.
"""
from __future__ import annotations

import asyncio
import contextlib
import sys

CONNECT_SECONDS = 10


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while data := await reader.read(65536):
        writer.write(data)
        await writer.drain()
    if writer.can_write_eof():
        writer.write_eof()  # the other direction may still be sending its answer


async def relay(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, target: tuple[str, int]) -> None:
    upstream = None
    try:
        service_reader, upstream = await asyncio.wait_for(asyncio.open_connection(*target), CONNECT_SECONDS)
        async with asyncio.TaskGroup() as copies:
            request = copies.create_task(_copy(reader, upstream))
            await _copy(service_reader, writer)
            request.cancel()  # the service closed, so do not wait for a caller that may be gone
    except* (OSError, TimeoutError):
        pass  # a dropped connection or a stopped service: the caller sees its connection close
    finally:
        for stream in (upstream, writer):
            if stream is not None:
                stream.close()
                with contextlib.suppress(OSError):
                    await stream.wait_closed()


async def main(port: str, service: str) -> None:
    host, _, service_port = service.rpartition(":")
    target = (host, int(service_port))
    server = await asyncio.start_server(lambda reader, writer: relay(reader, writer, target), "0.0.0.0", int(port))
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))

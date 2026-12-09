"""Minimal egress proxy: HTTPS CONNECT only, to an allowlist of hosts.

Runs in its own container, which is the agent container's only way out.
Standard library only, so it runs from the sandbox image without extras.
"""
from __future__ import annotations

import argparse
import asyncio
import ipaddress
import socket
import sys


def host_allowed(host: str, patterns: list) -> bool:
    host = host.lower().rstrip(".")
    for pattern in patterns:
        pattern = pattern.lower()
        if pattern.startswith("*."):
            if host.endswith(pattern[1:]):
                return True
        elif host == pattern:
            return True
    return False


def parse_connect(line: str):
    parts = line.split()
    if len(parts) != 3 or parts[0] != "CONNECT":
        return None
    host, sep, port = parts[1].rpartition(":")
    if not sep or not port.isdigit():
        return None
    return host.strip("[]"), int(port)


async def resolve_checked(host: str, port: int, allow_private: bool) -> str:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    for info in infos:
        address = info[4][0]
        if allow_private or ipaddress.ip_address(address).is_global:
            return address
    raise PermissionError("resolves only to non-public addresses")


async def _pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except OSError:
        pass
    finally:
        writer.close()


def make_handler(hosts: list, ports: list, allow_private: bool):
    async def handle(reader, writer):
        try:
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
            first = head.split(b"\r\n", 1)[0].decode("latin-1")
            target = parse_connect(first)
            if not target or target[1] not in ports or not host_allowed(target[0], hosts):
                print(f"DENY {first}", flush=True)
                writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
                return
            address = await resolve_checked(*target, allow_private)
            up_reader, up_writer = await asyncio.open_connection(address, target[1])
            print(f"ALLOW {target[0]}:{target[1]}", flush=True)
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))
        except (OSError, asyncio.TimeoutError, asyncio.IncompleteReadError,
                asyncio.LimitOverrunError) as exc:
            print(f"ERROR {exc!r}", file=sys.stderr, flush=True)
        finally:
            writer.close()
    return handle


async def serve(port, hosts, ports, allow_private):
    server = await asyncio.start_server(make_handler(hosts, ports, allow_private), "0.0.0.0", port)
    print("READY", flush=True)
    async with server:
        await server.serve_forever()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--listen", type=int, default=3128)
    parser.add_argument("--host", action="append", default=[])
    parser.add_argument("--port", type=int, action="append", default=[])
    parser.add_argument("--allow-private", action="store_true")
    args = parser.parse_args()
    asyncio.run(serve(args.listen, args.host, args.port or [443], args.allow_private))


if __name__ == "__main__":
    main()

"""Loopback TCP-to-SOCKS5 bridge for PostgreSQL and Redis on the home tailnet node.

The Render container uses Tailscale userspace networking, which exposes a SOCKS5
proxy rather than a normal TUN interface. Django database/Redis clients do not
natively use that proxy, so this small bridge gives them ordinary loopback TCP
ports and carries each connection through Tailscale's SOCKS5 proxy.
"""

from __future__ import annotations

import argparse
import asyncio
import ipaddress
import logging
import struct
from typing import Tuple

LOG = logging.getLogger("cfs.tcp_socks_bridge")


async def _read_socks5_reply(reader: asyncio.StreamReader) -> None:
    version, reply, _reserved, address_type = await reader.readexactly(4)
    if version != 5:
        raise OSError("SOCKS5 proxy returned an invalid protocol version")

    if address_type == 1:  # IPv4
        await reader.readexactly(4)
    elif address_type == 3:  # Domain name
        length = (await reader.readexactly(1))[0]
        await reader.readexactly(length)
    elif address_type == 4:  # IPv6
        await reader.readexactly(16)
    else:
        raise OSError("SOCKS5 proxy returned an unknown address type")

    await reader.readexactly(2)  # Bound port
    if reply != 0:
        raise OSError(f"SOCKS5 CONNECT failed with reply code {reply}")


async def _open_via_socks5(
    socks_host: str,
    socks_port: int,
    target_host: str,
    target_port: int,
) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    proxy_reader, proxy_writer = await asyncio.open_connection(socks_host, socks_port)
    try:
        # Offer SOCKS5 with no authentication (proxy is loopback-only).
        proxy_writer.write(b"\x05\x01\x00")
        await proxy_writer.drain()
        if await proxy_reader.readexactly(2) != b"\x05\x00":
            raise OSError("SOCKS5 proxy did not accept no-authentication mode")

        try:
            address = ipaddress.ip_address(target_host)
            if address.version == 4:
                encoded_address = b"\x01" + address.packed
            else:
                encoded_address = b"\x04" + address.packed
        except ValueError:
            domain = target_host.encode("idna")
            if len(domain) > 255:
                raise ValueError("Target hostname is too long for SOCKS5")
            encoded_address = b"\x03" + bytes([len(domain)]) + domain

        request = b"\x05\x01\x00" + encoded_address + struct.pack("!H", target_port)
        proxy_writer.write(request)
        await proxy_writer.drain()
        await _read_socks5_reply(proxy_reader)
        return proxy_reader, proxy_writer
    except Exception:
        proxy_writer.close()
        try:
            await proxy_writer.wait_closed()
        except OSError:
            pass
        raise


async def _copy_stream(
    source: asyncio.StreamReader,
    destination: asyncio.StreamWriter,
) -> None:
    try:
        while True:
            chunk = await source.read(65536)
            if not chunk:
                break
            destination.write(chunk)
            await destination.drain()
    finally:
        # Propagate a TCP half-close so the other direction can finish cleanly.
        try:
            if destination.can_write_eof():
                destination.write_eof()
                await destination.drain()
        except (ConnectionError, OSError, RuntimeError):
            pass


async def _handle_client(
    client_reader: asyncio.StreamReader,
    client_writer: asyncio.StreamWriter,
    *,
    socks_host: str,
    socks_port: int,
    target_host: str,
    target_port: int,
    service_name: str,
) -> None:
    remote_writer: asyncio.StreamWriter | None = None
    try:
        remote_reader, remote_writer = await _open_via_socks5(
            socks_host, socks_port, target_host, target_port
        )
        LOG.debug("Opened %s tunnel to %s:%d", service_name, target_host, target_port)

        tasks = [
            asyncio.create_task(_copy_stream(client_reader, remote_writer)),
            asyncio.create_task(_copy_stream(remote_reader, client_writer)),
        ]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)
        for task in pending:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for task in done:
            error = task.exception()
            if error:
                raise error
    except Exception as exc:
        LOG.warning("%s tunnel connection ended: %s", service_name, exc)
    finally:
        client_writer.close()
        try:
            await client_writer.wait_closed()
        except OSError:
            pass
        if remote_writer is not None:
            remote_writer.close()
            try:
                await remote_writer.wait_closed()
            except OSError:
                pass


def _handler(args: argparse.Namespace, target_port: int, service_name: str):
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await _handle_client(
            reader,
            writer,
            socks_host=args.socks_host,
            socks_port=args.socks_port,
            target_host=args.target_host,
            target_port=target_port,
            service_name=service_name,
        )

    return handle


async def _serve(args: argparse.Namespace) -> None:
    pg_server = await asyncio.start_server(
        _handler(args, args.pg_target_port, "PostgreSQL"),
        host="127.0.0.1",
        port=args.pg_listen_port,
    )
    redis_server = await asyncio.start_server(
        _handler(args, args.redis_target_port, "Redis"),
        host="127.0.0.1",
        port=args.redis_listen_port,
    )

    LOG.info(
        "PostgreSQL bridge: 127.0.0.1:%d -> %s:%d via SOCKS5 %s:%d",
        args.pg_listen_port,
        args.target_host,
        args.pg_target_port,
        args.socks_host,
        args.socks_port,
    )
    LOG.info(
        "Redis bridge: 127.0.0.1:%d -> %s:%d via SOCKS5 %s:%d",
        args.redis_listen_port,
        args.target_host,
        args.redis_target_port,
        args.socks_host,
        args.socks_port,
    )

    async with pg_server, redis_server:
        await asyncio.gather(pg_server.serve_forever(), redis_server.serve_forever())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socks-host", default="127.0.0.1")
    parser.add_argument("--socks-port", type=int, default=1055)
    parser.add_argument("--target-host", default="100.107.107.22")
    parser.add_argument("--pg-listen-port", type=int, default=15432)
    parser.add_argument("--pg-target-port", type=int, default=5433)
    parser.add_argument("--redis-listen-port", type=int, default=16379)
    parser.add_argument("--redis-target-port", type=int, default=6379)
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        asyncio.run(_serve(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()

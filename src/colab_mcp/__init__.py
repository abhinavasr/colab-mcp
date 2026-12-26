# Copyright 2026 Google Inc.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import argparse
import asyncio
import datetime
import logging
import tempfile
import sys
from urllib.parse import urlsplit

from fastmcp import FastMCP
from fastmcp.utilities import logging as fastmcp_logger

from colab_mcp.auth import PairingOAuthProvider
from colab_mcp.plugin_key import make_plugin_key
from colab_mcp.remote import add_remote_tools
from colab_mcp.session import ColabProxyClient, ColabSessionProxy
from colab_mcp.skills_index import add_skill_routes
from colab_mcp.websocket_server import ColabWebSocketServer


mcp = FastMCP(name="ColabMCP")


def init_logger(logdir):
    log_filename = datetime.datetime.now().strftime(
        f"{logdir}/colab-mcp.%Y-%m-%d_%H-%M-%S.log"
    )
    logging.basicConfig(
        format="%(asctime)s %(levelname)s:%(message)s",
        datefmt="%m/%d/%Y %I:%M:%S %p",
        filename=log_filename,
        level=logging.INFO,  # Set the minimum logging level to capture
    )
    fastmcp_logger.get_logger("colab-mcp").info("logging to %s" % log_filename)


def parse_args(v):
    parser = argparse.ArgumentParser(
        description="ColabMCP is an MCP server that lets you interact with Colab."
    )
    parser.add_argument(
        "-l",
        "--log",
        help="if set, use this directory as a location for logfiles (if unset, will log to %s/colab-mcp-logs/)"
        % tempfile.gettempdir(),
        action="store",
        default=tempfile.mkdtemp(prefix="colab-mcp-logs-"),
    )
    parser.add_argument(
        "-p",
        "--enable-proxy",
        help="if set, enable the runtime proxy (enabled by default).",
        action="store_true",
        default=True,
    )
    parser.add_argument(
        "--transport",
        choices=["stdio", "http"],
        default="stdio",
        help="stdio = for a local agent (default). http = for remote clients such as Batiyao.",
    )
    parser.add_argument(
        "--public-url",
        help="with http: the https address clients reach this server at, without a path",
    )
    parser.add_argument("--host", default="127.0.0.1", help="with http: listen here")
    parser.add_argument("--port", type=int, default=8000, help="with http: listen here")
    parser.add_argument(
        "--make-plugin-key",
        metavar="CLIENT_JSON",
        help="sign in to Google and print the key for the Batiyao plugin, then exit",
    )
    args = parser.parse_args(v)
    if args.transport == "http":
        url = urlsplit(args.public_url or "")
        local = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1")
        if not url.hostname or not (url.scheme == "https" or local):
            parser.error("--transport http needs --public-url https://<your host>")
        if url.path.strip("/") or url.query or url.fragment:
            parser.error("--public-url must not have a path, for example /mcp")
        args.public_url = f"{url.scheme}://{url.netloc}"
    return args


def create_http_server(proxy_client: ColabProxyClient, public_url: str):
    """Builds the remote server: fixed tools, public skills and pairing sign-in."""
    auth = PairingOAuthProvider(public_url)
    server = FastMCP(
        name="ColabMCP",
        instructions="Works in the Google Colab notebook open on the person's computer.",
        auth=auth,
    )
    notebook = add_remote_tools(server, proxy_client)
    add_skill_routes(server)
    return server, auth, notebook


async def run_http(args):
    async with ColabWebSocketServer() as wss, ColabProxyClient(wss) as proxy_client:
        server, auth, notebook = create_http_server(proxy_client, args.public_url)
        print(
            f"MCP address:  {args.public_url}/mcp\nPairing code: {auth.display_code}",
            file=sys.stderr,
            flush=True,
        )
        try:
            await server.run_async(
                transport="http", host=args.host, port=args.port, show_banner=False
            )
        finally:
            await notebook.close()


async def main_async(args):
    init_logger(args.log)

    if args.transport == "http":
        await run_http(args)
        return

    if args.enable_proxy:
        logging.info("enabling session proxy tools")
        session_mcp = ColabSessionProxy()
        await session_mcp.start_proxy_server()
        mcp.mount(session_mcp.proxy_server)
        for middleware in session_mcp.middleware:
            mcp.add_middleware(middleware)

    try:
        await mcp.run_async()

    finally:
        if args.enable_proxy:
            await session_mcp.cleanup()


def main() -> None:
    args = parse_args(sys.argv[1:])
    if args.make_plugin_key:
        key = make_plugin_key(args.make_plugin_key)
        print(f"\nYour Google key. Keep it secret, like a password:\n\n{key}\n")
        return
    asyncio.run(main_async(args))

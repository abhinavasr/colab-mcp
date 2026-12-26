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

"""Pairing-code sign-in for the HTTP transport.

The HTTP server can run code in the owner's Colab session, so it must never be
open to whoever finds its address. MCP clients sign in with OAuth 2.1 and PKCE;
the owner approves each one by typing the code printed in the server's terminal.
Everything is kept in memory: restarting the server signs every client out.
"""

import html
import secrets
import time
from collections import OrderedDict

from fastmcp.server.auth.auth import ClientRegistrationOptions, RevocationOptions
from fastmcp.server.auth.providers.in_memory import InMemoryOAuthProvider
from mcp.server.auth.provider import AuthorizationParams
from mcp.shared.auth import OAuthClientInformationFull
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

PAIR_PATH = "/pair"
PENDING_TTL = 10 * 60  # secs
MAX_PENDING = 100
# No 0/O or 1/I, so the code is easy to copy from a screen to a phone.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 12
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}


def _page(body: str, status: int = 200) -> HTMLResponse:
    return HTMLResponse(
        '<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        "<title>Connect to Colab</title>"
        "<style>body{font:18px system-ui;max-width:26rem;margin:3rem auto;padding:0 1rem}"
        "input,button{font:inherit;width:100%;padding:.7rem;margin:.4rem 0;box-sizing:border-box}"
        "</style>" + body,
        status_code=status,
        headers=PAGE_HEADERS,
    )


class PairingOAuthProvider(InMemoryOAuthProvider):
    def __init__(self, base_url: str):
        super().__init__(
            base_url=base_url,
            client_registration_options=ClientRegistrationOptions(enabled=True),
            revocation_options=RevocationOptions(enabled=True),
        )
        self.public_url = base_url.rstrip("/")
        self.pairing_code = "".join(
            secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH)
        )
        self._pending: OrderedDict[
            str, tuple[float, OAuthClientInformationFull, AuthorizationParams]
        ] = OrderedDict()

    @property
    def display_code(self) -> str:
        return "-".join(self.pairing_code[i : i + 4] for i in range(0, CODE_LENGTH, 4))

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """Sends the person to the pairing page instead of approving at once."""
        request_id = secrets.token_urlsafe(24)
        self._pending[request_id] = (time.time() + PENDING_TTL, client, params)
        while len(self._pending) > MAX_PENDING:
            self._pending.popitem(last=False)
        return f"{self.public_url}{PAIR_PATH}?request={request_id}"

    def get_routes(self, *args, **kwargs) -> list[Route]:
        return [
            *super().get_routes(*args, **kwargs),
            Route(PAIR_PATH, self._pair, methods=["GET", "POST"]),
        ]

    async def _pair(self, request: Request) -> Response:
        request_id = request.query_params.get("request", "")
        pending = self._pending.get(request_id)
        if pending is None or pending[0] < time.time():
            self._pending.pop(request_id, None)
            return _page(
                "<h1>This page has expired</h1><p>Go back to the app and connect again.</p>",
                400,
            )
        _, client, params = pending

        error = ""
        if request.method == "POST":
            form = await request.form()
            typed = "".join(c for c in str(form.get("code", "")).upper() if c.isalnum())
            if secrets.compare_digest(typed.encode(), self.pairing_code.encode()):
                del self._pending[request_id]
                return RedirectResponse(
                    await super().authorize(client, params),
                    status_code=302,
                    headers={"Cache-Control": "no-store"},
                )
            error = "<p><strong>That code is not right. Check the terminal and try again.</strong></p>"

        name = html.escape(client.client_name or "An app")
        target = html.escape(
            f"{params.redirect_uri.scheme}://{params.redirect_uri.host or ''}"
        )
        return _page(
            f"<h1>Connect to Colab</h1><p>{name} ({target}) wants to read and change "
            "your Colab notebook and run code in it.</p>"
            "<p>To allow it, type the pairing code shown in the terminal where "
            f"colab-mcp is running.</p>{error}"
            '<form method="post"><input name="code" aria-label="Pairing code" '
            'autocomplete="off" autocapitalize="characters" autofocus required>'
            "<button>Connect</button></form>",
            403 if error else 200,
        )

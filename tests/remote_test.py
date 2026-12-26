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

import asyncio
import base64
import hashlib
import json
import re
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

from fastmcp import Client, FastMCP
from fastmcp.exceptions import ToolError
import httpx
import pytest

import colab_mcp
from colab_mcp import remote
from colab_mcp.skills_index import SCHEMA, load_skills, parse_skill

BASE = "http://localhost:8000"
INDEX = "/.well-known/agent-skills/index.json"


class FakeColab:
    """Stands in for the tools the Colab page offers over its websocket."""

    def __init__(self):
        self.cells = []
        self.gate = asyncio.Event()
        self.gate.set()
        self.outputs = [{"output_type": "stream", "text": ["42\n"]}]
        self.server = FastMCP("fake-colab")
        self.count = 0
        for fn in (
            self.get_cells,
            self.add_code_cell,
            self.add_text_cell,
            self.run_code_cell,
            self.update_cell,
            self.move_cell,
            self.delete_cell,
        ):
            self.server.tool(fn)

    def _add(self, kind, source, index):
        self.count += 1
        cell = {"id": f"c{self.count}", "cell_type": kind, "source": [source]}
        self.cells.insert(index, cell)
        return "ok"

    def _find(self, cell_id):
        return next(c for c in self.cells if c["id"] == cell_id)

    def get_cells(self, includeOutputs: bool = False) -> str:
        return json.dumps({"cells": self.cells})

    def add_code_cell(self, cellIndex: int, code: str, language: str) -> str:
        return self._add("code", code, cellIndex)

    def add_text_cell(self, cellIndex: int, content: str) -> str:
        return self._add("markdown", content, cellIndex)

    async def run_code_cell(self, cellId: str) -> str:
        await self.gate.wait()
        self._find(cellId)["outputs"] = self.outputs
        return json.dumps({"outputs": self.outputs})

    def update_cell(self, cellId: str, content: str) -> str:
        self._find(cellId)["source"] = content
        return "ok"

    def move_cell(self, cellId: str, cellIndex: int) -> str:
        cell = self._find(cellId)
        self.cells.remove(cell)
        self.cells.insert(cellIndex, cell)
        return "ok"

    def delete_cell(self, cellId: str) -> str:
        self.cells.remove(self._find(cellId))
        return "ok"


@pytest.fixture(autouse=True)
def browser(monkeypatch):
    opened = Mock()
    monkeypatch.setattr(remote.webbrowser, "open_new", opened)
    return opened


@pytest.fixture
def proxy():
    p = Mock()
    p.wss.token, p.wss.port = "secret", 1234
    p.is_connected.return_value = True
    return p


@pytest.fixture
def built(proxy):
    return colab_mcp.create_http_server(proxy, BASE)


async def finish(client, run_id):
    for _ in range(100):
        result = await client.call_tool("get_run_status", {"run_id": run_id})
        if result.structured_content["status"] in remote.DONE:
            return result
        await asyncio.sleep(0.02)
    raise AssertionError("run did not finish")


async def call(client, tool, **arguments):
    return (await client.call_tool(tool, arguments)).structured_content


@pytest.mark.asyncio
async def test_notebook_tools(proxy, built):
    colab = FakeColab()
    async with Client(colab.server) as inner, Client(built[0]) as client:
        proxy.proxy_mcp_client = inner
        note = await call(client, "add_text_cell", text="# Title")
        code = await call(client, "add_code_cell", code="x = 1")
        await call(client, "edit_cell", cell_id=code["cell_id"], content="x = 2")
        await call(client, "move_cell", cell_id=code["cell_id"], position=1)
        cells = (await call(client, "list_cells"))["cells"]
        assert [(c["title"], c["type"], c["position"]) for c in cells] == [
            ("x = 2", "code", 1),
            ("# Title", "text", 2),
        ]

        run = await call(client, "run_cell", cell_id=code["cell_id"])
        done = (await finish(client, run["run_id"])).structured_content
        assert (done["status"], done["progress"], done["output"]) == (
            "succeeded",
            100,
            "42\n",
        )
        assert (await call(client, "read_cell", cell_id=code["cell_id"]))[
            "output"
        ] == "42\n"

        with pytest.raises(ToolError, match="written note"):
            await call(client, "run_cell", cell_id=note["cell_id"])
        with pytest.raises(ToolError, match="from 1 to 2"):
            await call(client, "move_cell", cell_id=note["cell_id"], position=9)
        await call(client, "delete_cell", cell_id=note["cell_id"])
        with pytest.raises(ToolError, match="Call list_cells"):
            await call(client, "delete_cell", cell_id=note["cell_id"])


@pytest.mark.asyncio
async def test_run_queue_pictures_and_errors(proxy, built):
    colab = FakeColab()
    colab.gate.clear()
    async with Client(colab.server) as inner, Client(built[0]) as client:
        proxy.proxy_mcp_client = inner
        first = await call(client, "run_code", code="a")
        second = await call(client, "run_code", code="b")
        await asyncio.sleep(0.05)
        status = await call(client, "get_run_status", run_id=first["run_id"])
        assert (status["status"], status["progress"]) == ("running", 0)
        status = await call(client, "get_run_status", run_id=second["run_id"])
        assert (status["status"], status["queue_position"]) == ("queued", 1)

        colab.outputs = [
            {"output_type": "display_data", "data": {"image/png": "aGk=\n"}}
        ]
        colab.gate.set()
        result = await finish(client, second["run_id"])
        assert [c.type for c in result.content] == ["text", "image"]
        assert result.content[1].data == "aGk="

        colab.outputs = [
            {"output_type": "error", "ename": "NameError", "evalue": "no x"}
        ]
        third = await call(client, "run_code", code="x")
        done = (await finish(client, third["run_id"])).structured_content
        assert done["status"] == "failed"
        assert "NameError: no x" in done["message"]


@pytest.mark.asyncio
async def test_browser_closing_fails_the_run(proxy, built):
    colab = FakeColab()
    colab.gate.clear()
    async with Client(colab.server) as inner, Client(built[0]) as client:
        proxy.proxy_mcp_client = inner
        run = await call(client, "run_code", code="a")
        await asyncio.sleep(0.05)
        proxy.is_connected.return_value = False
        done = (await finish(client, run["run_id"])).structured_content
        assert done["status"] == "failed"
        assert "open_notebook" in done["message"]


@pytest.mark.asyncio
async def test_not_connected(proxy, built, browser):
    proxy.is_connected.return_value = False
    async with Client(built[0]) as client:
        with pytest.raises(ToolError, match="open_notebook"):
            await call(client, "list_cells")
        assert (await call(client, "open_notebook"))["status"] == "waiting"
    assert "mcpProxyToken=secret&mcpProxyPort=1234" in browser.call_args[0][0]


@pytest.mark.asyncio
async def test_tools_and_skills_follow_the_guide(built):
    tools = await built[0].get_tools()
    for tool in tools.values():
        assert tool.annotations.readOnlyHint is not None
        assert tool.annotations.destructiveHint is not None
        assert tool.output_schema["type"] == "object"
        assert len(tool.description.split(". ")[0]) <= 90, tool.name

    used = set()
    for name, content in load_skills().items():
        header, body = parse_skill(content)
        assert header["name"] == name
        assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) and len(name) <= 64
        assert "Use when they ask" in header["description"]
        assert len(header["description"]) <= 260
        assert 2 <= len(header["metadata"]["batiyao-asks"].split("; ")) <= 3
        assert len(content) < 1500
        named = {t for t in tools if re.search(rf"\b{t}\b", body)}
        assert 1 <= len(named) <= 5
        used |= named
    assert used == set(tools)


@pytest.mark.asyncio
async def test_public_routes_and_sign_in(built):
    server, auth, _ = built
    app = server.http_app()
    transport = httpx.ASGITransport(app=app)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url=BASE) as http,
    ):
        index = await http.get(INDEX)
        assert index.headers["content-type"] == "application/json"
        assert "cache-control" in index.headers
        assert index.json()["$schema"] == SCHEMA
        for entry in index.json()["skills"]:
            skill = await http.get(entry["url"])
            assert skill.headers["content-type"].startswith("text/markdown")
            digest = hashlib.sha256(skill.content).hexdigest()
            assert entry["digest"] == f"sha256:{digest}"
        for missing in ("/", "/.well-known/agent-skills/nope/SKILL.md"):
            assert (await http.get(missing)).status_code == 404

        message = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        }
        headers = {"Accept": "application/json, text/event-stream"}
        refused = await http.post("/mcp", json=message, headers=headers)
        assert refused.status_code == 401
        assert "resource_metadata" in refused.headers["www-authenticate"]

        redirect = "http://localhost:9/cb"
        client = (
            await http.post(
                "/register",
                json={
                    "client_name": "<b>App</b>",
                    "redirect_uris": [redirect],
                    "token_endpoint_auth_method": "none",
                },
            )
        ).json()
        verifier = "v" * 50
        challenge = (
            base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest())
            .rstrip(b"=")
            .decode()
        )
        response = await http.get(
            "/authorize",
            params={
                "client_id": client["client_id"],
                "redirect_uri": redirect,
                "response_type": "code",
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "state": "s",
            },
        )
        page = response.headers["location"]
        assert page.startswith(f"{BASE}/pair?request=")
        assert "<b>App" not in (await http.get(page)).text
        assert (await http.post(page, data={"code": "WRONG"})).status_code == 403
        assert not auth.auth_codes

        approved = await http.post(page, data={"code": auth.display_code.lower()})
        location = approved.headers["location"]
        assert location.startswith(redirect)
        assert (await http.get(page)).status_code == 400  # used once only
        token = await http.post(
            "/token",
            data={
                "grant_type": "authorization_code",
                "client_id": client["client_id"],
                "code": parse_qs(urlsplit(location).query)["code"][0],
                "redirect_uri": redirect,
                "code_verifier": verifier,
            },
        )
        headers["Authorization"] = f"Bearer {token.json()['access_token']}"
        accepted = await http.post("/mcp", json=message, headers=headers)
        assert accepted.status_code == 200


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--public-url", "http://example.com"],
        ["--public-url", "https://example.com/mcp"],
    ],
)
def test_http_needs_a_public_https_root(arguments):
    with pytest.raises(SystemExit):
        colab_mcp.parse_args(["--transport", "http", *arguments])


def test_stdio_is_still_the_default():
    assert colab_mcp.parse_args([]).transport == "stdio"

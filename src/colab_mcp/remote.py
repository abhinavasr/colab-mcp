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

"""A fixed set of notebook tools for remote clients such as Batiyao.

Over stdio, Colab's own tools appear once a browser connects. A remote client
reads the tool list once, and its small model needs plain descriptions, stable
names and structured results, so the HTTP server offers these tools instead.
They follow https://developer.batiyao.com/mcp.
"""

import asyncio
from collections import OrderedDict
from dataclasses import dataclass, field
import json
import logging
import re
import secrets
import time
from typing import Annotated, Any, Literal
import webbrowser

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.tools.tool import ToolResult
from mcp.types import ImageContent, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from colab_mcp.session import ColabProxyClient
from colab_mcp.websocket_server import COLAB, SCRATCH_PATH

CALL_TIMEOUT = 30.0  # secs, for everything except running code
MAX_RUNS = 50
MAX_TEXT = 4000
MAX_IMAGES = 3

NOT_CONNECTED = (
    "No Colab notebook is connected. Call open_notebook, then wait for the notebook "
    "to load in the browser on the computer where colab-mcp runs."
)

# The names Colab's frontend may use for each input. The real one is picked from
# the schema the frontend sends, so a rename there does not break these tools.
INPUT_NAMES = {
    "cell_id": ("cellId", "cell_id", "id"),
    "source": ("code", "content", "source", "text", "markdown"),
    "index": ("cellIndex", "index", "newIndex", "targetIndex", "position"),
    "language": ("language",),
    "include_outputs": ("includeOutputs", "include_outputs"),
}

READ = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
ADD = ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False)
DESTROY = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False)
RUN = ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=True)

CellId = Annotated[
    str, Field(description="The cell's id, from list_cells or the tool that added it.")
]
RunState = Literal["queued", "running", "succeeded", "failed"]


class Connection(BaseModel):
    status: Literal["connected", "waiting"]
    message: str


class CellSummary(BaseModel):
    cell_id: str
    title: str = Field(description="The cell's first line.")
    type: str = Field(description="code = Python code. text = a written note.")
    position: int = Field(description="Its place in the notebook. The first is 1.")


class CellList(BaseModel):
    cells: list[CellSummary]


class CellDetail(CellSummary):
    source: str
    output: str


class CellChange(BaseModel):
    cell_id: str
    message: str


class RunStarted(BaseModel):
    run_id: str
    cell_id: str
    status: RunState
    message: str


class RunStatus(BaseModel):
    run_id: str
    cell_id: str
    status: RunState
    progress: int = Field(
        description="0 until the code ends, then 100. Colab does not report a percentage."
    )
    message: str
    queue_position: int = Field(description="How many runs are ahead. 0 = none.")
    output: str


@dataclass
class Run:
    run_id: str
    cell_id: str
    status: RunState = "queued"
    message: str = "Waiting for its turn"
    started: float | None = None
    output: str = ""
    images: list[ImageContent] = field(default_factory=list)
    task: asyncio.Task | None = None


def _clip(text: str) -> str:
    # The end matters most: that is where results and errors are printed.
    if len(text) <= MAX_TEXT:
        return text
    return f"[Shortened: the last {MAX_TEXT} characters]\n{text[-MAX_TEXT:]}"


def _join(value: Any) -> str:
    """Notebook text is stored as a string or as a list of lines."""
    if isinstance(value, list):
        return "".join(str(v) for v in value)
    return "" if value is None else str(value)


def _payload(result: Any) -> Any:
    """The JSON a frontend tool answered with, however it was wrapped."""
    if result.structured_content:
        data = result.structured_content
        if set(data) == {"result"}:
            data = data["result"]
        if not isinstance(data, str):
            return data
        text = data
    else:
        text = "\n".join(c.text for c in result.content if isinstance(c, TextContent))
    try:
        return json.loads(text)
    except ValueError:
        return text


def _dicts(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _dicts(child)
    elif isinstance(value, list):
        for child in value:
            yield from _dicts(child)


def _outputs(value: Any) -> tuple[str, list[ImageContent], str | None]:
    """Reads notebook outputs as text, pictures and an error, if there was one."""
    if isinstance(value, str):
        return value, [], None
    text: list[str] = []
    images: list[ImageContent] = []
    error = None
    for item in _dicts(value):
        kind = item.get("output_type") or item.get("outputType")
        if kind == "error":
            error = f"{item.get('ename', 'Error')}: {item.get('evalue', '')}"
            text.append(error)
        elif kind == "stream":
            text.append(_join(item.get("text")))
        elif kind in ("execute_result", "display_data"):
            data = item.get("data") or {}
            pictures = [m for m in ("image/png", "image/jpeg") if m in data]
            for mime in pictures:
                images.append(
                    ImageContent(
                        type="image",
                        mimeType=mime,
                        data=re.sub(r"\s", "", _join(data[mime])),
                    )
                )
            if not pictures and "text/plain" in data:
                text.append(_join(data["text/plain"]) + "\n")
    return "".join(text), images[:MAX_IMAGES], error


class Notebook:
    """Calls the tools of the Colab page that is connected right now."""

    def __init__(self, proxy: ColabProxyClient):
        self.proxy = proxy
        self.runs: OrderedDict[str, Run] = OrderedDict()
        self._run_lock = asyncio.Lock()
        # Two additions at once could not be told apart by _add_cell.
        self._add_lock = asyncio.Lock()

    async def _while_connected(self, call, timeout: float | None):
        """Awaits a frontend call, giving up if the browser goes away."""
        task = asyncio.ensure_future(call)
        deadline = None if timeout is None else time.monotonic() + timeout
        try:
            while True:
                done, _ = await asyncio.wait({task}, timeout=0.5)
                if done:
                    return task.result()
                if not self.proxy.is_connected():
                    raise ToolError(
                        "The Colab notebook was closed or lost its connection. "
                        "Call open_notebook to connect again."
                    )
                if deadline is not None and time.monotonic() > deadline:
                    raise ToolError(
                        "Colab did not answer in time. Check the notebook in the "
                        "browser, then try again."
                    )
        finally:
            task.cancel()

    async def call(self, tool: str, timeout: float | None = CALL_TIMEOUT, **values):
        if not self.proxy.is_connected():
            raise ToolError(NOT_CONNECTED)
        client = self.proxy.proxy_mcp_client
        tools = await self._while_connected(client.list_tools(), CALL_TIMEOUT)
        spec = next((t for t in tools if t.name == tool), None)
        if spec is None:
            raise ToolError(
                f"The connected Colab page does not offer {tool}. Reload the "
                "notebook in the browser, then try again."
            )
        properties = spec.inputSchema.get("properties", {})
        optional = {"language", "include_outputs"}
        arguments = {}
        for key, value in values.items():
            name = next((n for n in INPUT_NAMES[key] if n in properties), None)
            if name is not None:
                arguments[name] = value
            elif key not in optional:
                raise ToolError(
                    f"Colab changed its {tool} tool and no longer takes a {key}. "
                    "Update colab-mcp."
                )
        result = await self._while_connected(
            client.call_tool(tool, arguments, raise_on_error=False), timeout
        )
        if result.is_error:
            detail = _join(_payload(result))[:300]
            raise ToolError(f"Colab refused this: {detail or 'no reason given'}")
        return _payload(result)

    async def cells(self) -> list[dict]:
        data = await self.call("get_cells", include_outputs=True)
        if isinstance(data, dict):
            data = data.get("cells")
        if not isinstance(data, list) or not all(isinstance(c, dict) for c in data):
            raise ToolError(
                "Colab sent its cells in a form colab-mcp can't read. Update colab-mcp."
            )
        cells = []
        for position, raw in enumerate(data, 1):
            cell_id = (
                raw.get("id")
                or raw.get("cellId")
                or (raw.get("metadata") or {}).get("id")
            )
            source = _join(
                next((raw[k] for k in ("source", "content", "code") if k in raw), "")
            )
            kind = raw.get("cell_type") or raw.get("cellType") or raw.get("type")
            first_line = next((s for s in source.splitlines() if s.strip()), "")
            cells.append(
                {
                    "cell_id": str(cell_id or ""),
                    "title": first_line.strip()[:80] or "Empty cell",
                    "type": "code" if kind == "code" else "text",
                    "position": position,
                    "source": source,
                    "outputs": raw.get("outputs") or [],
                }
            )
        return cells

    async def cell(self, cell_id: str) -> dict:
        for cell in await self.cells():
            if cell["cell_id"] and cell["cell_id"] == cell_id:
                return cell
        raise ToolError(
            "No cell has that cell_id. Call list_cells and use a cell_id from it."
        )

    async def add_cell(self, tool: str, source: str, **values) -> str:
        """Adds a cell at the end and returns its id."""
        if not source.strip():
            raise ToolError(
                "There is nothing to add. Send the words or code to put in."
            )
        async with self._add_lock:
            before = await self.cells()
            await self.call(tool, source=source, index=len(before), **values)
            known = {c["cell_id"] for c in before}
            new = [c for c in await self.cells() if c["cell_id"] not in known]
        # The person may be typing in the notebook too, so prefer an exact match.
        match = [c for c in new if c["source"].strip() == source.strip()] or new
        if not match:
            raise ToolError(
                "The cell was sent but does not show in the notebook yet. "
                "Call list_cells to look for it before trying again."
            )
        return match[-1]["cell_id"]

    def start_run(self, cell_id: str) -> Run:
        run = Run(run_id=f"run_{secrets.token_hex(4)}", cell_id=cell_id)
        self.runs[run.run_id] = run
        finished = [r.run_id for r in self.runs.values() if r.status in DONE]
        for run_id in finished[: max(0, len(self.runs) - MAX_RUNS)]:
            del self.runs[run_id]
        run.task = asyncio.create_task(self._execute(run))
        return run

    async def _execute(self, run: Run) -> None:
        try:
            async with self._run_lock:
                run.status = "running"
                run.started = time.monotonic()
                result = await self.call("run_code_cell", None, cell_id=run.cell_id)
                text, images, error = _outputs(result)
                if not isinstance(result, str) and not (text or images):
                    # Colab may answer before or without the outputs: read the cell.
                    cell = await self.cell(run.cell_id)
                    text, images, error = _outputs(cell["outputs"])
            run.output, run.images = _clip(text), images
            run.status = "failed" if error else "succeeded"
            run.message = f"The code stopped with {error}" if error else "Finished"
        except ToolError as e:
            run.status, run.message = "failed", str(e)
        except asyncio.CancelledError:
            run.status, run.message = "failed", "The server was stopped"
            raise
        except Exception:
            logging.exception("run failed")
            run.status = "failed"
            run.message = (
                "Colab stopped answering. Check the notebook and run it again."
            )

    def queue_position(self, run: Run) -> int:
        if run.status != "queued":
            return 0
        ahead = list(self.runs.values())
        ahead = ahead[: ahead.index(run)]
        return sum(r.status not in DONE for r in ahead)

    async def close(self) -> None:
        tasks = [r.task for r in self.runs.values() if r.task and not r.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


DONE = ("succeeded", "failed")


def _started(run: Run) -> RunStarted:
    return RunStarted(
        run_id=run.run_id,
        cell_id=run.cell_id,
        status=run.status,
        message="Started. Call get_run_status with this run_id.",
    )


def add_remote_tools(server: FastMCP, proxy: ColabProxyClient) -> Notebook:
    notebook = Notebook(proxy)

    def connection() -> Connection:
        if proxy.is_connected():
            return Connection(status="connected", message="The notebook is connected.")
        return Connection(
            status="waiting",
            message="Not connected yet. The notebook must be open in the browser on "
            "the computer where colab-mcp runs.",
        )

    @server.tool(annotations=ADD)
    async def open_notebook() -> Connection:
        """Opens a new, empty Colab notebook on the person's computer: no code is run. Does nothing if one is already connected. Returns at once; poll get_connection_status until status is connected."""
        if not proxy.is_connected():
            webbrowser.open_new(
                f"{COLAB}{SCRATCH_PATH}#mcpProxyToken={proxy.wss.token}"
                f"&mcpProxyPort={proxy.wss.port}"
            )
        return connection()

    @server.tool(annotations=READ)
    async def get_connection_status() -> Connection:
        """Checks whether a Colab notebook is connected. It does not open one."""
        return connection()

    @server.tool(annotations=RUN)
    async def run_code(
        code: Annotated[str, Field(description="The complete Python code to run.")],
    ) -> RunStarted:
        """Adds new Python code to the open Colab notebook and runs it; may spend compute units. The code can change or delete files the notebook can reach. Returns a run_id at once; poll get_run_status with run_id."""
        cell_id = await notebook.add_cell("add_code_cell", code, language="python")
        return _started(notebook.start_run(cell_id))

    @server.tool(annotations=RUN)
    async def run_cell(cell_id: CellId) -> RunStarted:
        """Runs one code cell already in the Colab notebook again; may spend compute units. It adds no new code. Returns a run_id at once; poll get_run_status with run_id."""
        if (await notebook.cell(cell_id))["type"] != "code":
            raise ToolError(
                "That cell is a written note and can't run. Use the cell_id of a "
                "cell whose type is code."
            )
        return _started(notebook.start_run(cell_id))

    @server.tool(annotations=READ, output_schema=RunStatus.model_json_schema())
    async def get_run_status(
        run_id: Annotated[
            str, Field(description="The run_id from run_code or run_cell.")
        ],
    ) -> ToolResult:
        """Checks one run of Colab code and gives its output, with pictures. It does not start a run."""
        run = notebook.runs.get(run_id)
        if run is None:
            raise ToolError(
                "No run has that run_id. Use the run_id that run_code or run_cell returned."
            )
        message = run.message
        if run.status == "running":
            message = f"Running for {int(time.monotonic() - run.started)} seconds"
        status = RunStatus(
            run_id=run.run_id,
            cell_id=run.cell_id,
            status=run.status,
            progress=100 if run.status in DONE else 0,
            message=message,
            queue_position=notebook.queue_position(run),
            output=run.output,
        )
        return ToolResult(
            content=[
                TextContent(type="text", text=status.model_dump_json()),
                *run.images,
            ],
            structured_content=status.model_dump(),
        )

    @server.tool(annotations=READ)
    async def list_cells() -> CellList:
        """Lists the cells in the open Colab notebook, with titles. It does not give their full content."""
        return CellList(
            cells=[
                CellSummary(**{k: c[k] for k in CellSummary.model_fields})
                for c in await notebook.cells()
            ]
        )

    @server.tool(annotations=READ)
    async def read_cell(cell_id: CellId) -> CellDetail:
        """Reads one cell of the Colab notebook: its full content and last output. It runs nothing."""
        cell = await notebook.cell(cell_id)
        output, _, _ = _outputs(cell.pop("outputs"))
        return CellDetail(**cell, output=_clip(output))

    @server.tool(annotations=ADD)
    async def add_code_cell(
        code: Annotated[str, Field(description="The complete Python code to add.")],
    ) -> CellChange:
        """Adds Python code to the end of the Colab notebook without running it."""
        cell_id = await notebook.add_cell("add_code_cell", code, language="python")
        return CellChange(cell_id=cell_id, message="Added. It has not been run.")

    @server.tool(annotations=ADD)
    async def add_text_cell(
        text: Annotated[
            str, Field(description="The note to write. Markdown is allowed.")
        ],
    ) -> CellChange:
        """Adds a written note to the end of the Colab notebook. It adds no code."""
        cell_id = await notebook.add_cell("add_text_cell", text)
        return CellChange(cell_id=cell_id, message="Note added.")

    @server.tool(annotations=DESTROY)
    async def edit_cell(
        cell_id: CellId,
        content: Annotated[
            str,
            Field(description="The whole new content. It replaces all of the old."),
        ],
    ) -> CellChange:
        """Replaces the content of one cell in the Colab notebook. It does not run it."""
        await notebook.cell(cell_id)
        await notebook.call("update_cell", cell_id=cell_id, source=content)
        return CellChange(cell_id=cell_id, message="Changed. It has not been run.")

    @server.tool(annotations=ADD)
    async def move_cell(
        cell_id: CellId,
        position: Annotated[
            int, Field(ge=1, description="The new place. 1 = the top of the notebook.")
        ],
    ) -> CellChange:
        """Moves one cell to another place in the Colab notebook. Its content stays the same."""
        cells = await notebook.cells()
        if cell_id not in [c["cell_id"] for c in cells]:
            raise ToolError(
                "No cell has that cell_id. Call list_cells and use a cell_id from it."
            )
        if position > len(cells):
            raise ToolError(f"position must be from 1 to {len(cells)}.")
        await notebook.call("move_cell", cell_id=cell_id, index=position - 1)
        return CellChange(cell_id=cell_id, message="Moved.")

    @server.tool(annotations=DESTROY)
    async def delete_cell(cell_id: CellId) -> CellChange:
        """Deletes one cell from the Colab notebook, with its output. Other cells stay."""
        await notebook.cell(cell_id)
        await notebook.call("delete_cell", cell_id=cell_id)
        return CellChange(cell_id=cell_id, message="Deleted.")

    return notebook

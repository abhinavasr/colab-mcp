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

"""Publishes the bundled Agent Skills (discovery format 0.2.0) over HTTP."""

import hashlib
from importlib.resources import files

from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
import yaml

SKILLS_PATH = "/.well-known/agent-skills"
SCHEMA = "https://schemas.agentskills.io/discovery/0.2.0/schema.json"
HEADERS = {"Cache-Control": "public, max-age=300"}


def load_skills() -> dict[str, bytes]:
    """Returns each skill's exact bytes, by name."""
    root = files("colab_mcp") / "skills"
    return {
        d.name: (d / "SKILL.md").read_bytes()
        for d in sorted(root.iterdir(), key=lambda d: d.name)
        if d.is_dir() and (d / "SKILL.md").is_file()
    }


def parse_skill(content: bytes) -> tuple[dict, str]:
    """Splits a SKILL.md into its frontmatter and its body."""
    _, header, body = content.decode().split("---\n", 2)
    return yaml.safe_load(header), body


def build_index(skills: dict[str, bytes]) -> dict:
    return {
        "$schema": SCHEMA,
        "skills": [
            {
                "name": name,
                "type": "skill-md",
                "description": parse_skill(content)[0]["description"],
                "url": f"{SKILLS_PATH}/{name}/SKILL.md",
                # Computed from the bytes served, so it can never go stale.
                "digest": f"sha256:{hashlib.sha256(content).hexdigest()}",
            }
            for name, content in skills.items()
        ],
    }


def add_skill_routes(server: FastMCP) -> None:
    skills = load_skills()
    index = build_index(skills)

    @server.custom_route(f"{SKILLS_PATH}/index.json", methods=["GET"])
    async def skills_index(request: Request) -> Response:
        return JSONResponse(index, headers=HEADERS)

    @server.custom_route(f"{SKILLS_PATH}/{{name}}/SKILL.md", methods=["GET"])
    async def skill_file(request: Request) -> Response:
        content = skills.get(request.path_params["name"])
        if content is None:
            return Response("Not found", status_code=404)
        return Response(content, media_type="text/markdown", headers=HEADERS)

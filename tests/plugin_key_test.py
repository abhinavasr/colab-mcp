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

import json
from unittest.mock import Mock

import pytest

import colab_mcp
from colab_mcp import plugin_key


@pytest.fixture
def flow(monkeypatch):
    fake = Mock()
    fake.from_client_secrets_file.return_value.run_local_server.return_value = Mock(
        client_id="id", client_secret="secret", refresh_token="refresh"
    )
    monkeypatch.setattr(plugin_key, "InstalledAppFlow", fake)
    return fake


def test_prints_the_key_and_exits(flow, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["colab-mcp", "--make-plugin-key", "c.json"])
    colab_mcp.main()
    line = next(s for s in capsys.readouterr().out.splitlines() if s.startswith("{"))
    assert json.loads(line) == {
        "client_id": "id",
        "client_secret": "secret",
        "refresh_token": "refresh",
    }


def test_refuses_a_sign_in_without_a_lasting_key(flow):
    credentials = flow.from_client_secrets_file().run_local_server()
    credentials.refresh_token = None
    with pytest.raises(SystemExit):
        plugin_key.make_plugin_key("c.json")

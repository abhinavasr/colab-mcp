# Colab-mcp

An MCP server for bridging your local agent to a Colab session in the browser.

# Supported Clients
This MCP server requires client support for `notifications/tools/list_changed` and for the client to be running locally on your device. 

Popular clients that fit these criteria include:
- Gemini CLI
- Claude Code
- Windsurf


# Setup

- Install `uv` (`pip install uv`)
- Configure for usage (eg for mcp.json style services):

```
...
  "mcpServers": {
    "colab-mcp": {
      "command": "uvx",
      "args": ["git+https://github.com/googlecolab/colab-mcp"],
      "timeout": 30000
    }
  }
...
```

(If you have a non-standard default package index (**Googlers**), you may also need to add `--index https://pypi.org/simple`)

# Use from Batiyao (plugin)

This repository is also a [Batiyao AI plugin](https://developer.batiyao.com/ai-plugins). It runs on
your phone and needs no computer or tunnel once it is set up. It uses Google's hosted Colab service
(`colaboratory.googleapis.com/mcp`), so code runs on a Colab computer of its own. It does not see or
change the notebook in your browser: for that, use the remote HTTP mode below.

**1. Make a Google key, once, on a computer**

1. In the [Google Cloud console](https://console.cloud.google.com), make a project and turn on the
   API `colaboratory.googleapis.com`.
2. Set up the Google Auth Platform for that project, with yourself as the user. Set its publishing
   status to **In production**: in **Testing**, Google ends the key after 7 days.
3. Create an OAuth client of the type **Desktop app** and download its JSON file.
4. Run this and sign in. It prints the key as one line:

```shell
uvx git+https://github.com/abhinavasr/colab-mcp --make-plugin-key client_secret.json
```

The key can run code in Colab as you, so treat it like a password.

**2. Add the plugin**

In Batiyao, open **Connectors**, add `https://github.com/abhinavasr/colab-mcp`, paste the key into its
settings and switch it on. Then ask with `/colab-runner`.

**Tools:** `run_code`, `get_run_status`, `list_runs`, `list_computers`, `stop_computer`. Colab may
spend compute units while a computer is on.

**Files:** `batiyao-plugin.json` (the manifest), `plugin/plugin.js` (the code), `plugin/icon.png` and
[`plugin/PRIVACY.md`](plugin/PRIVACY.md). The tools are listed in both the manifest and the code; the
tests check that they match. Run them with `node --test tests/plugin_test.mjs`.

# Use from Batiyao (remote HTTP)

`--transport http` turns the server into a remote MCP service that follows the
[Batiyao MCP guide](https://developer.batiyao.com/mcp). The default stdio mode is unchanged.

The server still runs on your own computer, next to the browser that shows the notebook. The
phone reaches it through an https address that you provide, such as a tunnel to port 8000:

```shell
uvx git+https://github.com/abhinavasr/colab-mcp --transport http --public-url https://colab.example.com
```

1. Point `https://colab.example.com` at `http://127.0.0.1:8000`, at the root of the host. The
   skills are found only at the root.
2. In Batiyao, add the MCP service `https://colab.example.com/mcp`.
3. On the sign-in page, type the pairing code printed in the terminal.
4. Ask it to open Colab. The notebook opens in the browser on your computer.

**Security:** a paired client can run any code in your notebook, including on files the notebook
can reach. Never share the pairing code. Restarting the server signs every client out and makes a
new code, so remove and add the service again after a restart.

| Address | Sign-in | What it is |
| --- | --- | --- |
| `/mcp` | Yes | The MCP endpoint (Streamable HTTP) |
| `/.well-known/agent-skills/index.json` | No | The Agent Skills index, discovery 0.2.0 |
| `/.well-known/agent-skills/<name>/SKILL.md` | No | One skill for each job |

The skills are in `src/colab_mcp/skills`. Their digests are computed when the server starts.

# Issues & Discussions

We are using GitHub [discussions](https://github.com/googlecolab/colab-mcp/discussions) as the
place for issue discussion and feature requests. As discussions mature into action items, we
will add those items as issues. This helps us ensure that issues in the issue tracker are
well-understood, deduplicated, and actionable. For these reasons, **please do <u>NOT</u> open
issues directly.** 

# Contributing 
We unfortunately don't have the bandwidth to support review of external contributions, and we 
don't want user PRs to languish, so we aren't accepting any external contributions right now.

If you have a great idea or pain point, we would love to hear about it on our 
[discussions](https://github.com/googlecolab/colab-mcp/discussions) page - the preferred place 
for issue discussion and feature requests.

# Internal - For Colab Developers

### Prerequisites

- `uv` is required (`pip install uv`)
- Configure git hooks to run repo presubmits

```shell
git config core.hooksPath .githooks
```

### Gemini CLI setup

```
...
  "mcpServers": {
    "colab-mcp": {
      "command": "uv",
      "args": ["run", "colab-mcp"],
      "cwd": "/path/to/github/colab-mcp",
      "timeout": 30000
    }
  }
...
```

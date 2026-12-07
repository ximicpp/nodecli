# nodecli

[简体中文](README.zh-CN.md) · [Install & Setup](docs/install.md) · [LLM Setup Prompt](multi-node-setup-prompt.md)

**Make remote Linux, macOS, and Windows machines feel local to your coding LLM.**

`nodecli` gives AI coding agents (Codex, Claude Code, Cursor, and other terminal-driven LLMs) one uniform interface across local and SSH-connected machines—with **zero remote daemons**. Drop a tiny [`.nodes.toml`](project.example.toml) into a project, and the LLM runs commands, edits files, checks logs, and reads target-side `AGENTS.md` instructions without manually crafting `ssh` commands, translating paths, or fighting nested shell quoting.

## How Transparency Works

Declare each machine's project root and default node once in `.nodes.toml`:

```toml
node = "linux-node"

[roots]
local = "."
linux-node = "/srv/app"
mac-node = "/Users/dev/app"
windows-node = "D:/work/app"

[programs.linux-node]
python = ".venv/bin/python"
```

From then on, running from any local subdirectory automatically maps to the exact same path on the target machine:

```text
Local controller (C:\work\app\src)          Target machine (resolved automatically)
──────────────────────────────────          ───────────────────────────────────────
nodecli -- python -m pytest        ───────▶ linux-node : /srv/app/src   (.venv/bin/python)
nodecli --node mac-node -- swift   ───────▶ mac-node   : /Users/dev/app/src
nodecli --node local -- git status ───────▶ local      : C:\work\app\src
```

## Built for LLMs

- **One command surface, local or remote**: Run programs (`nodecli -- <argv>`), shell pipelines (`run --command`), file operations (`read` / `write` / `copy` / `hash`), and background jobs (`start` / `job` / `cancel`) identically across Windows, Linux, and macOS.
- **No nested SSH quoting traps**: Native arguments are passed directly without PowerShell/POSIX re-parsing; multiline scripts and inputs stream cleanly via `--stdin-file`.
- **Token-efficient, failure-honest JSON**: `--json --compact` keeps routine successes minimal, while preserving full diagnostics (`status`, `exit_code`, `job_id`, `stderr`) whenever a command fails, times out, or drops mid-flight.
- **Daemonless supervision for long builds**: Each job runs under an owned process group (Win32 Job Object on Windows, process group on POSIX) with UTF-8-safe paginated logs, disconnect recovery, and verified cancellation (`cancelled_verified`).
- **Context-aware for agents**: `nodecli --json context --instructions` reports the resolved node, mapped `cwd`, and loads applicable `AGENTS.md` / `AGENTS.override.md` files on the target machine before the LLM edits anything.

## Quick Examples

```sh
# Inspect resolved node, mapped directory, and target-side AGENTS.md
nodecli --json context --instructions

# Run on the project's default node (subdirectory mapped automatically)
nodecli --json --compact -- git status
nodecli --json --compact -- python -m pytest

# Override the target machine for a single call
nodecli --json --compact --node mac-node -- git status

# Read, write, and cross-node copy with the same relative project paths
nodecli read --path src/main.py
nodecli copy --source-node local --source artifact.bin --destination-node linux-node --destination dist/artifact.bin

# Start, inspect, and cleanly cancel long-running builds
nodecli start -- make -j16
nodecli job --job-id <job_id>
nodecli cancel --job-id <job_id>
```

## Get Started

- **Install manually**: Follow the [Installation and Setup Guide](docs/install.md) using [nodes.example.toml](nodes.example.toml) and [project.example.toml](project.example.toml).
- **Let your LLM set it up**: Paste the [Multi-node Setup Prompt](multi-node-setup-prompt.md) directly to your coding agent to install, configure SSH/relay nodes, and run end-to-end verification.

# nodecli

Run development commands on the machines you already have. One project can map to a local checkout, a Linux test box, a Windows machine, and a Mac. Pick a default per project and override it for a single command.

The controller provides one CLI for command execution, file access, and job control. SSH and SFTP carry remote operations. The target needs a reachable SSH/SFTP service and a working Python interpreter. Windows execution nodes need `pywin32`.

## Quick start

Use Python 3.11 or newer. Clone this repository into a fixed directory and create a virtual environment there.

### Windows controller

```powershell
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r requirements.txt
& ./.venv/Scripts/python.exe ./install_nodecli.py
```

Add `%USERPROFILE%\.local\bin` to your user PATH and open a new terminal.

### Linux or macOS controller

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

Save the script below as `nodecli` in a directory on your PATH, replace the two example absolute paths, and make the script executable.

```sh
#!/bin/sh
exec "/absolute/path/to/nodecli/.venv/bin/python" "/absolute/path/to/nodecli/node_tool.py" "$@"
```

### Configure and run

1. Copy [nodes.example.toml](nodes.example.toml) to `nodes.local.toml` in the tool directory. Set the local platform and Python path, fill in the SSH targets you use, and verify their host keys.
2. Use [project.example.toml](project.example.toml) to create `.nodes.toml` in the controller-side project directory. Set the default node and the actual root on each machine.
3. Run these commands from the project directory. Replace `linux-node` and `mac-node` with configured node IDs.

```text
nodecli doctor
nodecli probe --nodes linux-node mac-node
nodecli --json context --instructions
nodecli --json --compact program -- git status
nodecli --json --compact program --node mac-node -- git status
```

The `--node` override applies to that invocation. Each command uses the target's filesystem, interpreter, and tools. Keep the project copies in sync with your normal Git workflow.

Use `read`, `write`, `copy`, and `hash` for files. Use `start`, `job`, and `cancel` for long-running commands. After a connection loss, look up the original job ID to learn whether it is still running.

For a full setup walkthrough and a prompt you can give a coding agent, see the [中文配置与验收指南](多节点开发配置提示词.md).

## Tests

Install the requirements in a virtual environment, then run `python -m unittest discover -s tests -q` with that interpreter. The tests cover routing, CLI arguments and output, UTF-8 pagination, and Windows SSH command construction. They use local fixtures and mocked remote access.

# Install and configure nodecli

[README](../README.md) · [简体中文](install.zh-CN.md)

Install on the machine that will run `nodecli`. Use Python 3.11 or newer, and keep the cloned or extracted repository in a fixed directory since the launcher points to it.

## Install the launcher

### Windows

Run in PowerShell from the repository directory.

```powershell
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r requirements.txt
& ./.venv/Scripts/python.exe ./install_nodecli.py
```

Add `%USERPROFILE%\.local\bin` to your user PATH and open a new terminal.

### Linux and macOS

Run from the repository directory. Use the Python 3.11+ executable on your machine to create the environment.

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python ./install_nodecli.py
```

Add `~/.local/bin` to your PATH and open a new terminal.

Run `nodecli --help` to check the launcher. If the destination already has a manually created launcher, back it up or install to another PATH directory using `install_nodecli.py --bin-dir <directory>`.

## Configure and verify the local node

Copy [nodes.example.toml](../nodes.example.toml) to `nodes.local.toml` in the tool directory. In `[nodes.local]`, set `platform` to `windows`, `linux`, or `macos`. Set `shell` to `powershell` on Windows and `posix` on Linux or macOS. Set `programs.python` to the absolute path of the virtual environment's Python.

In a local Git checkout, create `.nodes.toml` with a local binding.

```toml
node = "local"

[roots]
local = "."
```

Run these commands from that checkout.

```sh
nodecli doctor
nodecli probe --nodes local
nodecli context --instructions
nodecli git status
```

## Add an SSH node

Fill in the target's address, account, home directory, working directory, and absolute Python path in `nodes.local.toml`. Authorize the controller's SSH key for the target account and verify the server host key in `known_hosts`. The target needs SSH/SFTP and Python. On a Windows target, install `pywin32` in its configured Python. Remove the sample `pending_setup` flag after the target is ready.

Add the node's real project path to `.nodes.toml` using [project.example.toml](../project.example.toml). Run `nodecli probe --nodes linux-node` and `nodecli --node linux-node git status`, replacing `linux-node` with your configured node ID. Set `node` in `.nodes.toml` to that ID if it should become the project's default.

For a coding agent handoff or Mac relay setup, see the [multi-node setup prompt](../multi-node-setup-prompt.md).

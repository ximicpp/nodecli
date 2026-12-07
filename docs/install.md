# Install and configure nodecli / 安装与配置 nodecli

[README](../README.md) · [English](#english) · [简体中文](#简体中文)

## English

Install on the machine that will run `nodecli`. Use Python 3.11 or newer, and keep the cloned or extracted repository in a fixed directory since the launcher points to it.

### Install the launcher

#### Windows

Run in PowerShell from the repository directory.

```powershell
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r requirements.txt
& ./.venv/Scripts/python.exe ./install_nodecli.py
```

Add `%USERPROFILE%\.local\bin` to your user PATH and open a new terminal.

#### Linux and macOS

Run from the repository directory. Use the Python 3.11+ executable on your machine to create the environment.

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python ./install_nodecli.py
```

Add `~/.local/bin` to your PATH and open a new terminal.

Run `nodecli --help` to check the launcher. If the destination already has a manually created launcher, back it up or install to another PATH directory using `install_nodecli.py --bin-dir <directory>`.

### Configure and verify the local node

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

### Add an SSH node

Fill in the target's address, account, home directory, working directory, and absolute Python path in `nodes.local.toml`. Authorize the controller's SSH key for the target account and verify the server host key in `known_hosts`. The target needs SSH/SFTP and Python. On a Windows target, install `pywin32` in its configured Python. Remove the sample `pending_setup` flag after the target is ready.

Add the node's real project path to `.nodes.toml` using [project.example.toml](../project.example.toml). Run `nodecli probe --nodes linux-node` and `nodecli --node linux-node git status`, replacing `linux-node` with your configured node ID. Set `node` in `.nodes.toml` to that ID if it should become the project's default.

For a coding agent handoff or Mac relay setup, see the [multi-node setup prompt](../multi-node-setup-prompt.md).

---

## 简体中文

在运行 `nodecli` 的机器上安装。使用 Python 3.11 或更高版本，把克隆或解压后的仓库放在固定目录，启动器会引用这个位置。

### 安装启动器

#### Windows

在仓库目录打开 PowerShell 并运行以下命令。

```powershell
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r requirements.txt
& ./.venv/Scripts/python.exe ./install_nodecli.py
```

把 `%USERPROFILE%\.local\bin` 加入用户 PATH，再打开新终端。

#### Linux 和 macOS

在仓库目录运行以下命令。创建虚拟环境时，使用机器上 Python 3.11 或更高版本的解释器。

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python ./install_nodecli.py
```

把 `~/.local/bin` 加入 PATH，再打开新终端。

运行 `nodecli --help` 检查启动器。若目标目录已有手工创建的启动器，先备份旧脚本，或用 `install_nodecli.py --bin-dir <目录>` 安装到另一个 PATH 目录。

### 配置并验收本机节点

将 [nodes.example.toml](../nodes.example.toml) 复制为工具目录下的 `nodes.local.toml`。在 `[nodes.local]` 中将 `platform` 设为 `windows`、`linux` 或 `macos`，Windows 的 `shell` 用 `powershell`，Linux 和 macOS 用 `posix`。将 `programs.python` 填为虚拟环境中 Python 的绝对路径。

在一个本地 Git 工程中创建 `.nodes.toml`，先绑定本机。

```toml
node = "local"

[roots]
local = "."
```

从这个工程目录运行以下命令。

```sh
nodecli doctor
nodecli probe --nodes local
nodecli context --instructions
nodecli git status
```

### 接入 SSH 节点

在 `nodes.local.toml` 中填写目标机的地址、账号、用户主目录、工作目录和 Python 绝对路径。给目标账号授权控制端 SSH 公钥。核验目标机的主机密钥后，将它登记到控制端的 `known_hosts`。目标机需要 SSH/SFTP 和 Python，Windows 执行节点还需在所配置的 Python 中安装 `pywin32`。接入信息确认后，移除示例中的 `pending_setup`。

参考 [project.example.toml](../project.example.toml)，在 `.nodes.toml` 中填写该节点真实的工程路径。执行 `nodecli probe --nodes linux-node` 和 `nodecli --node linux-node git status`，把 `linux-node` 换成实际节点 ID。如果要将其设为默认节点，把 `.nodes.toml` 中的 `node` 改为该 ID。

需要把配置交给 LLM，或接入走 Linux 中继的 Mac 时，参阅[多节点开发配置提示词](../多节点开发配置提示词.md)。

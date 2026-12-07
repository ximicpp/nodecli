# Multi-node development setup prompt

[简体中文](多节点开发配置提示词.md)

Install `nodecli` on the machine running the LLM. It uses SSH/SFTP to reach development, build, and test nodes. `local` always refers to the machine running the current CLI. The tool directory's `nodes.local.toml` stores this controller's connection settings. Each project's `.nodes.toml` stores its default node and the project root on each machine. Each machine keeps its own source checkout and runtime environment.

Copy the entire prompt below to the LLM on the target machine. Extract the setup bundle into a fixed directory that the machine can access. Fill in any known details in the setup information at the end. Pass credentials through the machines' existing secure channels.

## Copy-ready prompt

Set up multi-node development across Windows, Linux, and macOS from this machine, and verify it through the installed `nodecli` entry point. First check the operating system, working directory, existing CLI, project binding, and any instructions that apply on this machine. Read `README.md`, `nodes.example.toml`, `project.example.toml`, and `requirements.txt` in the tool's source directory. If you received a setup bundle, extract it. If a compatible tool directory already exists, use it. When some connection details are missing, complete the local installation and set up the nodes that are ready, then list the missing details together with the affected nodes.

### 1. Confirm the machine roles and network layout

If the LLM on this machine will run commands on other machines, set it up as a controller. If this machine will accept work from an existing controller, set up its SSH/SFTP access, Python interpreter, and project directory, then verify it from that controller. If it will serve both roles, verify each role. Use approved accounts, network routes, directories, and node IDs. Manage each controller's configuration and credentials independently.

Every controller registers its own machine as `local`. The node IDs below are examples from the template. Replace them with the IDs your team uses. Confirm addresses, accounts, and paths against the setup information at the end of this prompt and the actual machines.

| Example node ID | Machine and connection |
| --- | --- |
| `local` | The machine running the CLI. Configure it for its actual operating system. |
| `windows-node` | Remote Windows machine reached through OpenSSH/SFTP. |
| `linux-node` | Remote Linux machine reached through SSH/SFTP. |
| `mac-node` | Remote Mac reached over approved direct SSH or through a private reverse SSH tunnel on a Linux relay. |

### 2. Install the controller CLI

- If `nodecli` is already installed, check which executable resolves and run `nodecli --help` and `nodecli doctor`. Review the existing configuration before filling in missing settings. For a new installation, use Python 3.11 or newer to create `.venv` in the tool directory and install `requirements.txt`. Keep the source in a fixed, readable location because the launcher points to it.
- On Windows, run the following commands from the tool directory. Add `%USERPROFILE%\.local\bin` to the user PATH and verify `Get-Command nodecli` in a new terminal. If a launcher with the same name already exists, first identify the tool directory it belongs to.

```powershell
python -m venv .venv
& ./.venv/Scripts/python.exe -m pip install -r requirements.txt
& ./.venv/Scripts/python.exe ./install_nodecli.py
```

- On Linux and macOS, use the same installer. Add `~/.local/bin` to the user PATH and verify `command -v nodecli` in a new terminal.

```sh
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python ./install_nodecli.py
```

After installation, run `nodecli git status` or select a node for one call with `nodecli --node mac-node git status`. If you find an older hand-written POSIX launcher, install to another PATH directory with `install_nodecli.py --bin-dir <directory>`, or confirm who owns the old launcher and back it up before reinstalling. Add `--json` when you need structured results.

### 3. Configure connections and project bindings

1. Start from `nodes.example.toml` and create or update `nodes.local.toml` in the tool directory. Save it as UTF-8 without a BOM. Under `[nodes.local]`, set `transport = "local"`. Set `platform` to `windows`, `linux`, or `macos`. Set `shell` to `powershell` on Windows and `posix` on Linux or macOS. For each remote node, set `transport = "ssh"` and fill in the verified `platform`, `shell`, `host`, `port`, `username`, `home`, `cwd`, `programs.python`, `identity_file`, and `known_hosts`. Use an absolute Python path. The target needs Python for job supervision. On Windows targets, that interpreter also needs to import `win32job` from `pywin32`.
2. Confirm SSH/SFTP is enabled on the target and authorize the controller's public key for the login account. Confirm the server host key against a fingerprint provided by the administrator, then add it to `known_hosts`. Supply passphrases through a secure channel. On Windows controllers, `nodecli secret-set <secret_name> --from-env <variable_name>` reads a securely injected variable and stores the passphrase with the current user's DPAPI. On Linux and macOS controllers, set `secret_env` and supply that variable in the runtime environment. Keep private keys, passphrases, tokens, and credential state in controlled locations on their respective machines. Remove the example's `pending_setup` flag once the node details and dependencies are ready.
3. Configure a directly reachable Mac as a regular SSH node. If there is an existing Linux relay, confirm that the Mac's user LaunchAgent forwards a private socket on the relay back to `127.0.0.1:22` on the Mac. Set `jump_node` in the Mac entry. Set `proxy_command` to the argument array that runs on the Linux relay. Its entries are `<absolute path to Python on the relay>`, `<absolute path to ssh_socket_proxy.py on the relay>`, and `<absolute path to the socket on the relay>`. Use the included proxy script if you need to deploy it. The Mac entry's `host` and `port` must match the Mac host-key entry in `known_hosts`. The controller verifies the host keys and authenticates to Linux and the Mac separately.
4. Put `.nodes.toml` in the controller's project directory. An otherwise empty directory can serve as a project control directory. Replace these examples with paths that exist on the corresponding machines, and keep only the registered nodes this project uses. Before testing on multiple nodes, check the source and data versions using a version number, commit, or input hash.

```toml
node = "linux-node"

[roots]
local = "."
linux-node = "/home/example/project"
mac-node = "/Users/example/project"
windows-node = "C:/Projects/project"

[programs.linux-node]
python = ".venv/bin/python"
```

`[programs.<node>]` optionally defines project-specific interpreter aliases for `program` and `start`. Resolve relative alias paths from the project root on that node. `run --command` uses the target shell's environment. Project roots and `--cwd` refer to paths on the target machine. `--node` overrides the node for one call. Change `node` in `.nodes.toml` to change the project's default.

### 4. Add the working conventions to the receiving LLM's persistent instructions

For Codex, merge these conventions into the applicable `AGENTS.md`. For other LLMs, use the equivalent persistent project or global instructions. Preserve the existing instructions and adapt node names for this controller.

- Follow the user's explicit node choice first, then the project instructions or binding, then any platform that identifies a single node. Use the local machine when none of those selects a node. If both the target and binding are unknown, check the nearest `.nodes.toml`. Windows paths can belong to either of two Windows machines, and POSIX paths can belong to Linux or macOS. Ask when the choice remains ambiguous. Keep discussion-only requests within discussion. When the user says only “remote,” first run `nodecli --json context --instructions` without `--node`. Use the bound remote or one already identified in the conversation. If there is no such context, use an available configured Linux node and check its context. Diagnose failures on the node where they occurred.
- Use local tools for local files and commands. Use `nodecli` for remote file access, search, Git, builds, and tests. First run `nodecli --json context --instructions` with the same `--node` and `--cwd`, then check the selected node, working directory, `cwd_verified`, and the applicable instructions. Check again when moving into a deeper directory to edit. For an unbound remote project, specify the node and absolute paths explicitly.
- Run remote commands with `nodecli --json --compact --node <node> -- <program and arguments>`. For pipes, redirects, and shell built-ins, pass a command string to `run --command` using the target shell's syntax. Pass complex multiline input from a local UTF-8 file with `--stdin-file` when the target program reads stdin. For structured requests, use `call --input <local JSON file>`.
- Check the CLI exit status and the returned `node`, `cwd`, `status`, any available `exit_code`, and nonempty `stderr`. For long-running jobs, use `start`, `job`, and `cancel`. If a call times out or returns `unknown`, inspect the original `job_id` before trying again. Confirm cancellation with `cancelled_verified=true`, and follow the returned offsets until you have read the complete paginated output. For a single-file transfer, use `copy` with both nodes and paths, then compare SHA-256 using `hash`. Use each project's existing Git or release workflow to manage source versions.

### 5. Verify through the installed entry point and report results

From a regular terminal, run `nodecli --help`, `nodecli doctor`, and `nodecli nodes`. Probe only the nodes authorized for this setup. Check the binding from the controller's project directory. The example uses a configured node named `linux-node`. Substitute your actual node IDs.

```text
nodecli probe --nodes linux-node
nodecli --json context --instructions
nodecli --json context --node linux-node --instructions
nodecli --json --compact --node linux-node python -c "import os, platform; print(platform.system()); print(os.getcwd())"
```

For an unbound project, specify `--node` and the target's absolute `--cwd` for context queries and program calls. For a bound project, run an additional check from a subdirectory that exists on both machines and verify the path mapping. On the nodes you connected, write and read a test file in an authorized temporary directory and compare its hash after a cross-node copy. If long-running job control is needed, use a temporary test job to verify `start`, `job`, and confirmed cancellation. Record configuration checks and natural-language node selection separately. Test node selection in an independent session with examples such as using the project binding, returning to the default after a one-call override, and resolving ambiguity between nodes on the same platform.

Report the current controller, the actual CLI path, probe and command results for each target, the project's default node, each machine's project root, and the locations of configuration files and verification evidence. For each failed, pending, or unverified node, include the non-secret details that are missing or the manual action still needed.

### Setup information

- Current machine role `<controller / execution node / both>`
- Tool directory `<absolute path to the tool source or extracted bundle on this machine>`
- Nodes to connect `<node ID, operating system, SSH address, port, and login account for each node>`
- Node home directories, default working directories, and control Python interpreters `<absolute paths on the target machines>`
- Controller SSH configuration `<key reference, known_hosts path, and how to obtain the trusted host fingerprint for each node>`
- Mac connection `<direct SSH, or the relay ID, proxy script path, and reverse tunnel socket path>`
- Existing controller access `<controller to use for verification if this machine is only an execution node>`
- Controller-side project directory `<absolute path>`
- Project roots and default node `<node IDs mapped to absolute target paths, plus the default node ID>`
- Temporary directories and build or test commands for verification `<provide per node when known and verify the remaining values on the target machines>`

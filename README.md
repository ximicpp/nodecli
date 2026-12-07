# nodecli

[English](#english) · [简体中文](#简体中文)

## English

**Transparent multi-node execution for coding LLMs—use remote Linux, macOS, and Windows machines just like local.**

`nodecli` gives AI coding agents (Codex, Claude Code, Cursor, and other terminal-driven LLMs) one uniform interface across local and SSH-connected machines—with **zero remote daemons**. Drop a tiny [`.nodes.toml`](project.example.toml) into a project, and the LLM runs commands, edits files, checks logs, and reads target-side `AGENTS.md` instructions without manually crafting `ssh` commands, translating paths, or fighting nested shell quoting.

[Installation and setup](docs/install.md) · [LLM setup prompt](multi-node-setup-prompt.md)

### Usage

From a project with a [`.nodes.toml` binding](project.example.toml), use the default node or select one for a single command.

```sh
nodecli git status
nodecli --node mac-node git status
```

### LLM Prompt

Add this snippet to `AGENTS.md`, `CLAUDE.md`, or your coding agent's instructions:

```text
Use `nodecli` to work transparently across local and remote nodes.
- Node & context: Select node by explicit request -> `.nodes.toml` default -> unique platform -> `local` (ask if ambiguous). Before remote work or entering a deeper directory, run `nodecli --json context --instructions` with the same `--node`/`--cwd` to verify node, mapped `cwd`, and target `AGENTS.md`.
- Local vs remote: Use local tools on `local`. Use `nodecli` for all remote commands, Git, builds, tests, and file operations (`read`, `write`, `copy`, `hash`); files are not shared across machines.
- Commands: Prefer `nodecli --json --compact [--node <node>] -- <program> <args...>`. Put pipes, redirects, or shell built-ins in `nodecli --json --compact run [--node <node>] --command '...'` using target shell syntax. Pass multiline input via a local UTF-8 file with `--stdin-file`.
- Verification & long jobs: Check exit status, `node`, `cwd`, `status`, `exit_code`, and `stderr`. For jobs over 120s, use `start` -> `job --job-id <id>` (follow offsets until `has_more=false`) -> `cancel` (require `cancelled_verified=true`). On timeout or `unknown`, inspect the `job_id` before retrying.
```

---

## 简体中文

**为编码 LLM 透明化处理本机与远端节点——像用本机一样直接使用远端 Linux、macOS 和 Windows 机器。**

`nodecli` 为 AI 编码助手（Codex、Claude Code、Cursor 等终端驱动的 LLM）提供统一的多机执行层，且**远端零常驻进程**。只需在工程里放一份极简的 [`.nodes.toml`](project.example.toml)，LLM 就能用同一套命令在本机与多台 SSH 机器上执行构建、跑测试、读写文件、读取目标机 `AGENTS.md`——不再手动拼接 `ssh`、反复换算路径，也不再踩跨平台引号转义的坑。

[安装与配置](docs/install.zh-CN.md) · [给 LLM 的一键配置提示词](多节点开发配置提示词.md)

### 用法

从配置了 [`.nodes.toml` 绑定](project.example.toml) 的工程目录运行。第一条使用默认节点，第二条只切换当前命令。

```sh
nodecli git status
nodecli --node mac-node git status
```

### 给 LLM 的调用提示

将以下提示词加入 `AGENTS.md`、`CLAUDE.md` 或编码助手的系统指令中：

```text
使用 `nodecli` 透明调用本机与远端节点。
- 选机与上下文：按「用户明确指定 → `.nodes.toml` 默认节点 → 唯一平台匹配 → `local`」选机，有歧义先确认。执行远端操作或进入更深目录前，先用相同的 `--node`/`--cwd` 运行 `nodecli --json context --instructions`，核对节点、映射后的 `cwd` 及目标机 `AGENTS.md`。
- 本机与远端分工：本机直接用本地工具；远端命令、搜索、Git、构建、测试及文件读写（`read`/`write`/`copy`/`hash`）均走 `nodecli`，文件不跨机共享。
- 命令调用：优先用 `nodecli --json --compact [--node <节点>] -- <程序> <参数...>`；管道、重定向或 Shell 内置命令放进 `nodecli --json --compact run [--node <节点>] --command '...'`（按目标 Shell 语法）；多行复杂输入写到本机 UTF-8 文件并配 `--stdin-file`。
- 结果校验与长任务：核对退出码及返回的 `node`、`cwd`、`status`、`exit_code` 与 `stderr`。超过 120 秒的任务用 `start` → `job --job-id <id>`（按 offset 翻页读完）→ `cancel`（以 `cancelled_verified=true` 为准）；超时或 `unknown` 先查原 `job_id`，不盲目重提。
```

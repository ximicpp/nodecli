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

### Prompt Examples

Once set up, just tell your local coding LLM which machines to use—no SSH commands or remote paths needed:

- `"Run the tests on Linux and Mac, and summarize any platform-specific failures."`
- `"Split this workload into subtasks, dispatch them across Linux, Mac, and Windows in parallel, and gather the results."`
- `"Check the logs on Linux, fix the failing test, and re-run it there."`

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

### 给本地 LLM 的常用提示词

配置完成后，直接在本地像平常一样对编码 LLM 说话即可，无需写 SSH 命令或远端路径：

- 「在 Linux 和 Mac 上进行测试，汇总各平台的报错差异。」
- 「把这批任务拆成子任务，分别发到 Linux、Mac 和 Windows 上并行执行，最后汇总结果。」
- 「在 Linux 上排查日志并修复失败的用例，修完后在远端重跑验证。」

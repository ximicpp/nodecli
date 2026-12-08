# nodecli

[English](#english) · [简体中文](#简体中文)

## English

**Transparent multi-node execution for coding LLMs across Linux, macOS, and Windows.**

`nodecli` gives coding agents one interface to run commands, work with files, and read project instructions across local and SSH-connected machines. A project's [`.nodes.toml`](project.example.toml) maps each node to its project directory.

**One local LLM session coordinates all nodes.** The local agent plans the work, diagnoses failures, and summarizes results. Remote nodes run builds and tests through SSH using their own project environments.

[Installation and setup](docs/install.md) · [LLM setup prompt](multi-node-setup-prompt.md)

### Usage

From a project with a [`.nodes.toml` binding](project.example.toml), use the default node or select one for a single command.

```sh
nodecli git status
nodecli --node mac-node git status
```

### Prompt Examples

Once set up, just tell your local coding LLM which machines to use—no SSH commands or remote paths needed:

- `"Run the builds and tests across Linux, Mac, and Windows in parallel, then summarize the results here."`
- `"Run the tests on Linux and Mac."`
- `"Check the logs on Linux and fix the error."`

---

## 简体中文

**让编码 LLM 像用本机一样使用远端 Linux、macOS 和 Windows。**

`nodecli` 为本机和 SSH 节点提供统一的执行入口，用同一套命令运行程序、读写文件和查看工程指令。项目的 [`.nodes.toml`](project.example.toml) 记录各节点上的工程目录。

**一个本机 LLM 聊天协调所有节点。** 拆任务、分析报错和汇总结果都在当前聊天里完成。远端节点通过 SSH 在各自的工程环境中执行构建和测试。

[安装与配置](docs/install.md#简体中文) · [给 LLM 的一键配置提示词](多节点开发配置提示词.md)

### 用法

从配置了 [`.nodes.toml` 绑定](project.example.toml) 的工程目录运行。第一条使用默认节点，第二条只切换当前命令。

```sh
nodecli git status
nodecli --node mac-node git status
```

### 给本地 LLM 的常用提示词

配置完成后，直接在本地像平常一样对编码 LLM 说话即可，无需写 SSH 命令或远端路径：

- 「把构建和测试分到 Linux、Mac 和 Windows 上并行跑，然后在这里汇总结果。」
- 「在 Linux 和 Mac 上跑下测试。」
- 「看下 Linux 上的日志，把报错修好。」

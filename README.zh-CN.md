# nodecli

[English](README.md) · [安装与配置](docs/install.zh-CN.md) · [给 LLM 的一键配置提示词](多节点开发配置提示词.md)

**让远端 Linux、macOS 和 Windows 机器对编码 LLM 像本机一样透明。**

`nodecli` 为 AI 编码助手（Codex、Claude Code、Cursor 等终端驱动的 LLM）提供统一的多机执行层，且**远端零常驻进程**。只需在工程里放一份极简的 [`.nodes.toml`](project.example.toml)，LLM 就能用同一套命令在本机与多台 SSH 机器上执行构建、跑测试、读写文件、读取目标机 `AGENTS.md`——不再手动拼接 `ssh`、反复换算路径，也不再踩跨平台引号转义的坑。

## 透明化机制：一看就懂

在 `.nodes.toml` 中声明一次默认节点与各机工程根目录：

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

之后无论在本机哪个子目录调用，路径、默认节点和项目解释器都会自动透明映射：

```text
本机控制端 (C:\work\app\src)                目标机器（自动解析映射）
──────────────────────────────────          ───────────────────────────────────────
nodecli -- python -m pytest        ───────▶ linux-node : /srv/app/src   (.venv/bin/python)
nodecli --node mac-node -- swift   ───────▶ mac-node   : /Users/dev/app/src
nodecli --node local -- git status ───────▶ local      : C:\work\app\src
```

## 专为 LLM 设计

- **本地与远端一套接口**：程序执行（`nodecli -- <argv>`）、Shell 管道（`run --command`）、文件读写与跨机传输（`read` / `write` / `copy` / `hash`）、长任务管理（`start` / `job` / `cancel`）在 Windows / Linux / macOS 上行为完全一致。
- **告别多层 SSH 引号地狱**：原生参数直传，不经 PowerShell / POSIX 二次解析；多行脚本或复杂文本直接走 `--stdin-file`，UTF-8 与换行符原样保真。
- **省 Token、不吞错的结构化输出**：`--json --compact` 在成功时只返回精简字段；遇到失败、超时、截断或断连时完整保留 `status`、`exit_code`、`job_id`、`stderr`，绝不静默掩盖问题。
- **无常驻进程的长任务监督**：按需启动单任务监督器，通过 Windows Job Object / POSIX 进程组彻底回收子进程树；支持按 UTF-8 字符边界翻页读日志、断连后凭 `job_id` 续查，以及带验证的取消（`cancelled_verified`）。
- **自动带入目标机规则上下文**：`nodecli --json context --instructions` 一次返回解析后的节点、映射目录并加载目标机对应的 `AGENTS.md` / `AGENTS.override.md`，让 LLM 动手前先对齐远端规范。

## 常用示例

```sh
# 查看解析后的节点、映射目录，并加载目标机 AGENTS.md
nodecli --json context --instructions

# 在工程默认节点执行（自动保持当前子目录映射）
nodecli --json --compact -- git status
nodecli --json --compact -- python -m pytest

# 仅本次调用切换到另一台机器，不改动工程默认配置
nodecli --json --compact --node mac-node -- git status

# 用同一套相对路径读写与跨机传输文件
nodecli read --path src/main.py
nodecli copy --source-node local --source artifact.bin --destination-node linux-node --destination dist/artifact.bin

# 启动、分页查看与可靠取消耗时构建
nodecli start -- make -j16
nodecli job --job-id <job_id>
nodecli cancel --job-id <job_id>
```

## 快速开始

- **手动安装**：按[安装与配置指南](docs/install.zh-CN.md)安装启动器，参考模板 [nodes.example.toml](nodes.example.toml) 与 [project.example.toml](project.example.toml)。
- **交给 LLM 自动配好**：直接把[多节点开发配置提示词](多节点开发配置提示词.md)发给你的编码助手，即可自动完成安装、SSH/中继接入与端到端验收。

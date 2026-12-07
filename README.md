# nodecli

Run development commands on local and SSH-connected machines with one CLI. A project can have a different directory on each machine and a default node for everyday commands.

[Installation and setup (中文)](多节点开发配置提示词.md)

## Usage

From a project with a [`.nodes.toml` binding](project.example.toml), use the default node or select one for a single command.

```sh
nodecli program git status
nodecli program --node mac-node git status
```

# nodecli

[简体中文](README.zh-CN.md)

Run development commands on local and SSH-connected machines with one CLI. A project can have a different directory on each machine and a default node for everyday commands.

[Installation and setup](docs/install.md)

## Usage

From a project with a [`.nodes.toml` binding](project.example.toml), use the default node or select one for a single command.

```sh
nodecli git status
nodecli --node mac-node git status
```

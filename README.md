# nodecli

Run development commands on local and SSH-connected machines with one CLI. A project can have a different directory on each machine and a default node for everyday commands.

[Installation and setup (中文)](多节点开发配置提示词.md)

## Usage

Run from a project with a [`.nodes.toml` binding](project.example.toml). Replace `mac-node` with the node you want to use for a single command.

```sh
# Check the selected node, working directory, and project instructions.
nodecli --json context --instructions

# Run on the project's default node.
nodecli --json --compact program -- git status

# Run the same command on another node for this call only.
nodecli --json --compact program --node mac-node -- git status
```

Use `read`, `write`, and `copy` for files. For long-running commands, use `start` to get a job ID, then use `job` or `cancel` with that ID.

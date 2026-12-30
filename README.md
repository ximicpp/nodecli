# nodecli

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

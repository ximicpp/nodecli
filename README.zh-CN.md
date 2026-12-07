# nodecli

[English](README.md)

用同一个 CLI 在本机和 SSH 远端运行开发命令。每个工程可以映射到各台机器上的目录，并指定一个默认节点。

[安装与配置](docs/install.zh-CN.md)

## 用法

从配置了 [`.nodes.toml` 绑定](project.example.toml) 的工程目录运行。第一条使用默认节点，第二条只切换当前命令。

```sh
nodecli git status
nodecli --node mac-node git status
```

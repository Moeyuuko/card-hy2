# Card HY2

Card HY2 是为 CardputerZero（ARM64）开发的第三方 [Hysteria 2](https://github.com/HyNetworks/hysteria) 客户端。你可以在设备上管理节点、启动代理和查看连接状态，也可以通过 ZeroDesk 或 SSH 管理服务。

应用提供简体中文和英文界面。代理由 systemd 以独立的非 root 账号运行，退出界面后仍可保持连接。

## 实机截图

| 首页 | 节点管理 | 更多设置 |
| --- | --- | --- |
| ![首页显示代理状态和核心版本](screenshots/home.png) | ![节点列表，节点名称已打码](screenshots/nodes.png) | ![更多设置中的语言、局域网共享和开机启动选项](screenshots/more.png) |

## 主要功能

- **代理模式**：支持 SOCKS5 和本机 TUN，可按需向局域网共享 SOCKS5 代理。
- **节点管理**：支持中文显示名、分组、复制和连接测试，可通过二维码导入或分享节点。
- **订阅更新**：支持通过 HTTPS 导入和手动刷新逐行链接或 Base64 编码的 Hysteria 2 订阅。
- **连接诊断**：查看实时上下行速度、本次连接累计流量和最近一次核心错误。
- **运行与恢复**：支持开机启动、断线重连和手动恢复网络。配置写入中断后，应用会尝试回滚未完成的更改。
- **核心更新**：安装包内置 Hysteria 2 核心，可在设备上检查更新。新版核心启动验证失败时会尝试回退。

## 安装

将 ARM64 安装包复制到 CardputerZero，在安装包所在目录执行以下命令。已有旧版本时，可使用同一命令升级。

```sh
sudo apt install ./card-hy2_0.0.5_arm64.deb
```

## 快速开始

1. 从设备主屏幕或 ZeroDesk 启动 **Card HY2**。
2. 在「节点」中手动添加节点，或在「更多」中导入订阅。配有摄像头的设备也可扫码导入。
3. 选择节点，在首页选择代理模式并启动。首次使用建议先用 SOCKS5 验证连接。

使用 SOCKS5 时，在需要代理的应用中将代理地址设为 `127.0.0.1:1080`。要代理本机的 TCP 和 UDP 流量，可切换到 TUN 模式。

> 局域网共享默认关闭。开启后，SOCKS5 将监听 `0.0.0.0:1080`，无需认证。请仅在可信网络中启用。

操作说明、配置文件路径和故障排查请参阅[使用手册](docs/card-hy2-beta.md)。

## 从源码构建

在仓库根目录运行以下命令。

```sh
python3 packaging/build_deb.py
```

构建脚本按[核心版本清单](packaging/hysteria-core.json)下载并校验 Linux ARM64 核心，生成的 Debian 安装包位于 `dist/`。已有通过校验的核心缓存时，可离线构建。

## 许可证

Card HY2 采用 [MIT 许可证](LICENSE)。随安装包分发的 Hysteria 2 核心遵循其[上游许可证](packaging/hysteria-LICENSE.md)。

<p align="center">
  <img src="packaging/card-hy2-store.png" width="88" alt="Card HY2">
</p>
<h1 align="center">Card HY2</h1>
<p align="center">在 CardputerZero 上管理 Hysteria 2 节点，使用 SOCKS5 或 TUN 连接。</p>
<p align="center">
  <a href="https://github.com/Moeyuuko/card-hy2/releases/latest"><img src="https://img.shields.io/github/v/release/Moeyuuko/card-hy2?color=ed923f" alt="最新版本"></a>
  <img src="https://img.shields.io/badge/Linux-ARM64-39768f" alt="Linux ARM64">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-428564" alt="MIT 许可证"></a>
</p>
<p align="center">
  <a href="https://github.com/Moeyuuko/card-hy2/releases/latest">下载最新版</a> ·
  <a href="docs/card-hy2-beta.md">使用手册</a> ·
  <a href="https://github.com/Moeyuuko/card-hy2/issues">反馈问题</a> ·
  <a href="README_EN.md">English</a>
</p>

Card HY2 是一款第三方 Hysteria 2 客户端。安装包内置代理核心，支持简体中文和英文。你可以直接在设备上导入节点、测试连接、切换代理，也可以通过 ZeroDesk 或 SSH 管理服务。退出界面后，代理仍可在后台运行。

## 界面预览

| 首页 | 节点管理 | 连接详情 |
| --- | --- | --- |
| ![首页显示当前节点、代理模式和共享地址](docs/images/home.png) | ![节点列表显示分组和连接耗时](docs/images/nodes.png) | ![连接详情显示实时速度和累计流量](docs/images/stats.png) |

使用示例数据在本地渲染，原始分辨率为 320 × 170。

## 功能特性

- **节点管理**　手动添加、扫码导入或生成分享二维码。支持中文显示名、分组、复制和单节点连接测试。
- **订阅**　通过 HTTPS 导入和手动刷新订阅，支持逐行排列的 HY2 链接及其 Base64 编码。
- **连接诊断**　查看上传和下载速度、本次连接累计流量及最近一次核心错误。
- **后台运行**　支持开机启动、断线重连和手动恢复网络。配置写入意外中断后，应用会尝试回滚未完成的更改。
- **核心更新**　在设备上检查并安装新版核心。若启动验证失败，应用会尝试回退到上一版。

## 安装与使用

从 [GitHub Releases](https://github.com/Moeyuuko/card-hy2/releases/latest) 下载 ARM64 的 `.deb` 文件，复制到 CardputerZero。进入安装包所在目录，确保目录中只有一个匹配的版本，然后运行以下命令安装或升级。

```sh
sudo apt install ./card-hy2_*_arm64.deb
```

从设备主屏幕打开 **Card HY2**。在「节点」中手动添加或扫码导入节点，也可以在「更多」中设置订阅。选中节点后，回到首页选择代理模式并启动。

| 使用场景 | 模式 | 配置方式 |
| --- | --- | --- |
| 只让指定应用使用代理 | SOCKS5 | 在应用中将 SOCKS5 代理地址设为 `127.0.0.1:1080` |
| 代理本机的 TCP 和 UDP 流量 | TUN | 由系统路由接管，无需逐个配置应用 |

> 局域网共享默认关闭。开启后，其他设备无需认证即可通过本机的 `1080` 端口使用 SOCKS5 代理。请仅在可信网络中开启。

详细操作、订阅格式和故障排查见[使用手册](docs/card-hy2-beta.md)。

## 从源码构建

在仓库根目录运行以下命令。

```sh
python3 packaging/build_deb.py
```

脚本根据[版本清单](packaging/hysteria-core.json)下载并校验 Linux ARM64 核心，将安装包输出到 `dist/`。已有通过校验的核心缓存时，可离线构建。

## 致谢与许可

感谢 [Hysteria](https://github.com/HyNetworks/hysteria) 项目提供代理核心。Card HY2 由独立开发者维护，采用 [MIT 许可证](LICENSE)。随安装包分发的核心遵循[上游许可证](packaging/hysteria-LICENSE.md)。

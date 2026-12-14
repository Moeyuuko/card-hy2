<p align="center">
  <img src="packaging/card-hy2-store.png" width="88" alt="Card HY2">
</p>
<h1 align="center">Card HY2</h1>
<p align="center">Manage Hysteria 2 nodes on CardputerZero and connect over SOCKS5 or TUN.</p>
<p align="center">
  <a href="https://github.com/Moeyuuko/card-hy2/releases/latest"><img src="https://img.shields.io/github/v/release/Moeyuuko/card-hy2?color=ed923f" alt="Latest release"></a>
  <img src="https://img.shields.io/badge/Linux-ARM64-39768f" alt="Linux ARM64">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-428564" alt="MIT license"></a>
</p>
<p align="center">
  <a href="https://github.com/Moeyuuko/card-hy2/releases/latest">Download</a> ·
  <a href="docs/card-hy2-beta.md">User guide (Chinese)</a> ·
  <a href="https://github.com/Moeyuuko/card-hy2/issues">Report an issue</a> ·
  <a href="README.md">简体中文</a>
</p>

Card HY2 is a third-party Hysteria 2 client with a bundled proxy core and an interface in English and Simplified Chinese. Import nodes, test connections and switch proxies directly on the device, or manage the service through ZeroDesk or SSH. The proxy keeps running in the background when you close the interface.

## Screenshots

| Home | Nodes | Diagnostics |
| --- | --- | --- |
| ![Active node, proxy mode and LAN address](docs/images/home-en.png) | ![Node groups and connection times](docs/images/nodes-en.png) | ![Live transfer rates and session totals](docs/images/stats-en.png) |

Rendered locally at the native 320 × 170 resolution using sample data.

## Features

- **Nodes** — Add nodes manually, scan or share QR codes, and organize nodes with display names and groups. Copy a node or test its connection without switching away from the active proxy.
- **Subscriptions** — Import and manually refresh HTTPS subscriptions containing one HY2 link per line or a Base64-encoded list.
- **Diagnostics** — Check upload and download speeds, session totals and the latest core error.
- **Background service** — Enable startup at boot and automatic reconnection, or restore host networking manually. The app attempts to roll back interrupted configuration changes.
- **Core updates** — Check for updates on the device. If the new core fails its startup check, the app tries to restore the previous version.

## Installation and setup

Download the ARM64 `.deb` from [GitHub Releases](https://github.com/Moeyuuko/card-hy2/releases/latest) and copy it to your CardputerZero. In a directory containing only one matching package, run the following command to install or upgrade.

```sh
sudo apt install ./card-hy2_*_arm64.deb
```

Open **Card HY2** from the device home screen. Under **Nodes**, add a node manually or scan a QR code. You can also import a subscription under **More**. Select a node, return to the app home screen, choose a mode and start the proxy.

| Use case | Mode | Setup |
| --- | --- | --- |
| Proxy individual apps | SOCKS5 | Set the SOCKS5 proxy in each app to `127.0.0.1:1080` |
| Route device TCP and UDP traffic | TUN | Uses system routing with no per-app setup |

> LAN sharing is off by default. When enabled, other devices can use the SOCKS5 proxy on port `1080` without authentication. Enable it only on trusted networks.

See the [user guide (Chinese)](docs/card-hy2-beta.md) for controls, subscription formats and troubleshooting.

## Build from source

Run the following command from the repository root.

```sh
python3 packaging/build_deb.py
```

The script downloads and verifies the Linux ARM64 core specified in the [version manifest](packaging/hysteria-core.json) and writes the Debian package to `dist/`. Offline builds work with a verified cached core.

## Credits and license

Thanks to the [Hysteria project](https://github.com/HyNetworks/hysteria) for the proxy core. Card HY2 is independently maintained and distributed under the [MIT license](LICENSE). The bundled core is covered by its [upstream license](packaging/hysteria-LICENSE.md).

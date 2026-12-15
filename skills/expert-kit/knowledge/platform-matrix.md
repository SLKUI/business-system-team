# 平台构建矩阵（交付打包官 / 前端专家共用）

给跨平台打包用。命令为示例骨架，实际以项目技术栈与本机构建环境为准；**无构建环境就如实标注"仅提供源码与构建脚本"，不编造打包成功**。

## Web

| 项 | 说明 |
|----|------|
| 产物 | 静态站点 dist/ + 后端服务包 |
| 构建 | `npm run build` / `pnpm build` |
| 部署 | Nginx/静态托管 + 后端进程；给 docker-compose 更佳 |
| 校验 | 本地起服务，冒烟核心接口 |

## 桌面软件

| 平台 | 技术 | 命令骨架 | 注意 |
|------|------|----------|------|
| Windows | Electron | `electron-builder --win` | .exe/.msi，是否签名影响安装体验 |
| Linux | Electron | `electron-builder --linux` | deb/AppImage，glibc 版本兼容 |
| macOS Intel | Electron | `electron-builder --mac --x64` | 明确 x64 |
| macOS ARM | Electron | `electron-builder --mac --arm64` | Apple Silicon |
| macOS 通用 | Electron | `electron-builder --mac --universal` | 体积大但通吃 |
| 多平台轻量 | Tauri | `tauri build` | 体积小，需 Rust 工具链 |

⚠️ macOS 签名/公证需要 Apple 开发者账号；无证书时说明"未签名，用户需自行处理 Gatekeeper"。

## 移动 App

| 平台 | 命令骨架 | 注意 |
|------|----------|------|
| Android | `./gradlew assembleRelease` | 签名 keystore 用户自备 |
| iOS | Xcode archive | 需 Apple 账号与真机/模拟器 |
| 跨端 | `flutter build` / uni-app 打包 | 平台差异需逐端验证 |

## 后端服务

| 项 | 说明 |
|----|------|
| 打包 | Docker 镜像 / 可执行二进制 / 源码 + 依赖清单 |
| Go | `GOOS=linux GOARCH=amd64 go build`（交叉编译） |
| Python | requirements/lockfile + venv 脚本 |
| Node | package-lock + `npm ci --production` |

## 交付物校验

- 能算就算 sha256 校验和，算不了如实标注。
- 每个包标注：目标平台/架构/依赖/安装或启动方式/已知限制。
- 二进制交付需说明构建环境（OS/版本/工具链），便于复现。

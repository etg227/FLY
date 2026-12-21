# FLY

FLY 是基于 [Mihomo](https://github.com/MetaCubeX/mihomo) 的开源分流工具。Windows v0.11.1 默认启用**按需分流**。开始加速后，命中已勾选规则的新连接走日本节点，其他连接由 Mihomo 直连。请自备 Clash/Mihomo 订阅或本地节点。

[下载 Windows 版](https://github.com/etg227/FLY/releases/latest) · [安装说明](#安装) · [Android 测试说明](android/TESTING.md)

## Windows 快速开始

1. 在「设置」中填入订阅链接，每行一条。也可以选择本地模式，将节点写入 `private\nodes.yaml`。
2. 点击首页底部的「分流」或右上方的应用图标，打开「分流规则」。**首次使用时，所有适用于按需分流的规则都已勾选。** 取消不需要的项目。FLY 会记住手动取消的规则，以后新增的适用规则默认勾选。整浏览器规则只在兼容模式中提供。
3. 点击左上角的返回箭头，在首页选择「一键加速」。Windows 可能要求授权运行经校验的 Mihomo 内核。FLY 不会代开应用或浏览器窗口。运行中改动规则后，可直接在分流页或首页选择「重新应用」。

只想加速 Spotify 桌面客户端时，在「分流规则」里仅保留 Spotify。无需在客户端填写代理地址。如果 Spotify 已打开，旧连接可能继续沿用原线路，完全退出并重新启动客户端后再试。

从按需分流预览版升级时，已有的非空勾选列表会保留。兼容模式和按需分流分别保存选择。

### 窗口与快捷键

首次打开默认使用竖窗。点击右上角的布局按钮可切换横竖窗，拖动窗口边缘也能调整布局。宽窗会把快捷操作和加速按钮放在同一行。升级后保留已保存的窗口大小。

- 按 `Ctrl+K` 或 `Ctrl+F` 搜索应用、EXE 文件名或域名。搜索时「全选」和「全不选」只影响结果中的规则。
- 按 `Esc` 清空搜索，再按一次返回主页。设置页按 `Ctrl+S` 保存，按 `Esc` 取消。
- 按 `Ctrl+1` 到 `Ctrl+6` 依次打开主页、分流、流量、日志、关于和设置。

### 如何判断流量是否命中

| 规则 | 按需分流的范围 |
|---|---|
| 应用 | 按 EXE 进程名匹配。Spotify 只匹配 `Spotify.exe`，浏览器中的网页版不由该应用规则加速。 |
| 网站 | 同时匹配受支持的浏览器进程和已选域名及其子域名。例如，勾选 DMM 不会使同一浏览器里的其他网站全部走代理。 |
| 其他连接 | 未命中时走 `MATCH,DIRECT`。其他规则仍可能覆盖同一域名，例如「艦これ」和「DMM / FANZA」都包含 `dmm.com`。 |

网站规则支持 Chrome、Edge、Firefox、Brave 等[浏览器进程](backend/mihomo_config.py)，无需安装扩展。Mihomo 读取 HTTP Host、TLS 或 QUIC 握手中可见的主机名。加密握手、未列入规则的第三方域名和加速前已建立的连接都可能影响匹配。

按需分流启用 TUN，不修改 Windows 系统代理，不劫持 DNS。内核配置为 `dns-mode: disabled`、`dns-hijack: []`、`dns.enable: false`。端口 53、853 和局域网地址优先直连。**未选流量和 DNS 请求仍可能经过 Mihomo 直连。** 应用可以继续使用自己的加密 DNS。本机无法解析的域名可能仍然打不开。

Spotify 客户端的 UDP 443 连接会被拒绝，以促使客户端回落到 TCP。观察到代理回包只能说明采样时有数据返回，无法证明登录或整首歌曲播放成功。

### 日本节点如何选择

- **启动时**，FLY 按节点名称筛选日本线路，每次最多同时探测 6 个节点，在 35 秒内通过探测的节点中选择延迟最低的一个。没有节点通过时，本次启动会失败。节点名称不能证明实际出口地区。
- **单选内置服务时**，优先测试该服务的测速地址。**多选时**，每个节点先测同一个轻量地址，失败后若有备用地址，再试一个已选内置服务。按需分流不会逐个请求所有网站，也不会探测用户添加的私人网站。测速通过不保证每个服务都能登录、播放或通过地区检查。
- **运行中**，看门狗每 60 秒复测当前节点和最多 5 个轮换的备选。当前线路正常时，只有备选至少快 20 ms 且延迟降低至少 15% 才切换。连续拨号失败时立即检查其他线路，首批备选都失败会在同一轮 35 秒时限内继续分批检查。
- **运行中没有可用节点时**，代理组切到 `REJECT`，暂时拒绝命中规则的新连接，未命中流量继续直连。看门狗会自动复测并在有可用节点时恢复。

## 兼容模式

需要整浏览器、IP 段、关键词或端口规则时，先停止加速，再关闭「按需分流」并确认。重新启动 FLY 后默认回到按需分流。

| 项目 | 按需分流 | 兼容模式 |
|---|---|---|
| 流量入口 | 始终使用 TUN，保留本地 DNS | 根据规则使用 Windows 系统代理或 TUN，可能接管 DNS |
| 常用服务 | 每项可单独勾选 | 由「默认加速常用服务」总开关控制 |
| 选择节点 | 启动时重新比较延迟 | 上次节点通过检测且延迟不超过阈值时优先沿用，默认阈值 1000 ms |
| 多项测速 | 统一轻量探测，失败再试备用地址 | 手动勾选的内置服务测速地址都需可达，取其中最慢的响应。自定义网站只参与排序 |
| 运行时故障 | 暂停命中规则的新连接，自动重试 | 每分钟复测，连续 3 次失败或短期内多次拨号失败时尝试换线，无可用备选时停止加速 |

## 流量、日志与设置

- 「主页」显示当前节点和实时流量。「流量统计」区分日本节点和直连用量，历史保存在本机 `runtime\usage.json`。支持流量信息的订阅还会显示服务商返回的配额和到期信息。
- 「运行日志」同步写入 `runtime\fly.log`，超过 2 MB 时轮转到 `fly.log.1`。反馈问题时请只附故障时段的内容，并遮盖订阅链接、凭据、节点地址及私人域名。
- 「关于」可查看版本和分流说明。「设置」可管理节点和托盘行为。启用托盘后，关闭窗口可能仍在后台加速，可在托盘菜单中停止或退出。
- 支持多条订阅共用同一节点池。某条订阅暂时不可访问时，优先使用本地缓存，无缓存则跳过并写入日志。窗口位置、页面和规则选择保存在本机。

## 规则文件

内置规则位于 `rules\`。按需分流对应用规则只读取进程名，对网站规则只读取域名。整浏览器、IP 段、关键词和端口匹配仅供兼容模式使用。

规则文件支持以下字段。

- `domains`：域名后缀，如 `example.jp`
- `keywords`：域名关键词，适合 CDN 主机名
- `ip_cidrs`：目标 IP/CIDR 段
- `processes`：Windows 进程名；声明后该配置使用 TUN
- `ports`：目标端口；**注意这是全系统级匹配**（填 443 等于全部 HTTPS），请谨慎使用
- `latency_test_urls`：用于评估候选日本节点的服务端点
- `full_browser`：`true` 时为「整浏览器」配置（见下文）

示例：

```json
{
  "id": "my-jp-service",
  "name": "我的日区服务",
  "category": "Custom",
  "sort": 100,
  "launch_mode": "browser",
  "url": "https://example.jp/",
  "domains": ["example.jp"],
  "keywords": [],
  "ip_cidrs": [],
  "processes": [],
  "ports": [],
  "latency_test_urls": ["https://example.jp/"]
}
```

旧版规则 JSON 保持兼容。

### 兼容模式的进程类配置

包含 `processes` 的配置使用 Mihomo TUN。需要管理员权限时只对内核本体弹 UAC（见「UAC 信任边界」），FLY 程序自身保持普通权限；进程匹配会把该进程的全部流量送入代理组。

### 兼容模式的纯域名配置

若所选配置都不需要 TUN，FLY 会临时把 Windows 系统代理指向本地 Mihomo 混合端口。这**不**意味着浏览器被全局代理：Mihomo 仍按显式规则分流，未命中的请求走 `DIRECT`。停止时自动还原系统代理，异常退出后下次启动也会自动恢复。

### 兼容模式的整浏览器配置

DMM/FANZA 这类平台的页游本体从各游戏厂商自己的服务器/CDN 加载，域名无法穷举。为此保留一种**明确标注、勾选才生效**的配置：`full_browser: true`。

- 勾选后使用 TUN 匹配支持的浏览器进程，浏览器的非局域网流量走日本线路。其他使用系统代理的应用仍按各自规则分流；
- 界面上此类配置带「整浏览器」标签，玩完请停止加速；
- 内置的「DMM / FANZA」仍是窄域名配置；需要玩站内页游时勾选「DMM / FANZA 页游（整浏览器）」。

## 安装

### Release 版本

从 [GitHub Release](https://github.com/etg227/FLY/releases/latest) 下载 `launcher.exe`，放入可写的独立文件夹运行。

1. 首次启动从启动器内置包释放程序、规则和固定版本的 Mihomo 归档，校验后启动。无需安装 Python，离线也能打开界面。
2. 后续启动时从 GitHub Release 检查更新，校验包的 SHA-256 和版本。兼容时仅更新程序和规则，启动器或运行依赖变化时使用完整更新包。更新不会替换 `private/`、`core/` 或 `runtime/`。离线时继续使用已有版本。
3. 在「设置」中填写订阅或本地节点，再到「分流规则」确认需要加速的项目。

### 源码运行

安装 Python 3.11+ 后：

```powershell
pyw main.py
```

需要调试输出时：

```powershell
py -3 main.py
```

## 加速内核

FLY 使用 [mihomo](https://github.com/MetaCubeX/mihomo) 作为内核，当前固定为
**`v1.19.35 / mihomo-windows-amd64-v1-v1.19.35.zip`**。

内核采用 fail-closed 的固定信任链：

- 只从官方 GitHub Release 下载这一份精确 asset，不使用第三方镜像；
- 程序内固定该 zip 的 SHA-256：
  `41c6bb95874d4975a4438e7afbebbb148cfc3167bf81d421a7243ceb9a338962`；
- 下载后必须先通过固定 SHA-256，才允许解压；
- 已验证 zip 会保留为 `core\mihomo-verified.zip`；
- 每次真正执行 `mihomo.exe` 之前，FLY 会把当前 exe 与可信归档里的 exe 做内容校验；
- 完整性校验本身不会先执行 `mihomo.exe`，因此未知/被替换的 exe 不会因为“验证版本”而获得执行机会；
- 如果 exe 被杀软隔离、删除或修改，而可信归档仍正常，FLY 会直接离线恢复，不需要重新下载。

### 内核下载不了怎么办

可以手动下载**精确文件**：

<https://github.com/MetaCubeX/mihomo/releases/download/v1.19.35/mihomo-windows-amd64-v1-v1.19.35.zip>

把该 zip 原样保存为：

`core\mihomo-verified.zip`

然后重新启动 FLY。FLY 会先校验固定 SHA-256，再从归档自动恢复 `mihomo.exe`。
不要手动换成 compatible、go120/go12x、v2/v3 或其它 asset；它们即使版本号相同，字节内容也不同，
会被固定哈希拒绝。

### 升级内核版本

以下固定值在源码版和冻结 launcher 中各有一份，升级时必须一起更新，
`tests/test_core_integrity.py` 会检查一致性：

- `CORE_VERSION`
- `CORE_ASSET_NAME`
- `CORE_ZIP_SHA256`

## 节点来源

FLY 只使用用户自己提供的节点：

- Clash/Mihomo 订阅 URL；或
- `private\nodes.yaml`。

订阅 URL、UUID、凭据和本地自定义配置都保存在 `private\` 下，已被 `.gitignore` 排除。

日本节点按名称筛选：`Japan`、`JPN`、`JP`、`日本`、`Tokyo`、`Osaka`、`東京`、`大阪`、🇯🇵。FLY 无法保证服务商标注正确，也无法把拥挤的线路变成低延迟线路。

## 内置规则

| 类别 | 按需分流中默认勾选的规则 |
|---|---|
| 应用进程 | Spotify、Discord、ウマ娘（DMM 版）、NIKKE |
| 游戏与平台网站 | Granblue Fantasy、艦これ、DMM / FANZA |
| 其他网站 | Twitter / X、YouTube、Google 全家桶、Telegram、Pixiv |

按需分流中的 Telegram 规则只覆盖浏览器域名。兼容模式还可匹配内置的 MTProto IP 段。兼容模式中的 Spotify 规则同时覆盖桌面进程和服务域名，Discord 与 Spotify 都需要单独勾选。上表中的「其他网站」对应兼容模式的常用服务总开关。

YouTube 和 Pixiv 等服务可能消耗较多订阅流量。不需要时可在「分流规则」里取消勾选。

## 添加自己的加速网站

在「分流规则」中添加网站，粘贴网址并保存。例如，填写 `https://www.example.jp/` 通常会匹配 `example.jp` 及其子域名。填写 `https://game.example.jp/` 则仅匹配该子域名及其下级域名。直接填写 IP 生成的规则需要使用兼容模式。

个人规则保存在本机 `private\custom_profiles.json`，可在同一窗口通过「高级编辑 (JSON)」修改。兼容模式会用自定义网站的首页辅助排序，即使首页不响应探测，也不会仅因此阻止加速启动。

## 社区配置

通用规则欢迎向 `rules\` 提交 PR。请尽量缩小匹配范围，避免使用兜底规则。整浏览器类配置需说明理由。个人网站请通过应用内的自定义功能添加，并遵守所在地法律与站点条款。

## UAC 信任边界

TUN 模式需要管理员权限，但 v0.9.0 起 **FLY 的 Python 代码永远不提权**：

```
普通权限 GUI（main.py，可写目录里的脚本）
        │  ShellExecuteEx("runas") —— UAC 授权对象是内核本体
        ▼
管理员权限 mihomo.exe（固定 SHA-256；启动前在 Windows 文件锁内重新校验）
        │  exe / config / 路径目录从校验到 API ready 都禁止替换/rename
        │  仅负责 TUN 与流量转发
        ▲
        └─ GUI 通过带 secret 的本机 API 控制：选节点、拉日志流(/logs)、
           就绪检测；停止时通过 Job 或进程句柄结束内核
```

这样设计的意义：用户可写目录里的 `.py` 即使被同机恶意进程篡改，也只能以
普通权限运行——它可以尝试弹 UAC，但 UAC 授权对象是 mihomo.exe，而不是
「python.exe 执行任意脚本」。v0.9.0 还会在提权启动前对已生成配置保存内存
SHA-256，并用 Windows handle 同时锁住 mihomo.exe、config.yaml 以及两者从
应用根目录开始的路径目录：文件允许读但拒绝写/删除，目录允许正常子项 I/O
但拒绝 rename/delete。锁内再次校验二进制与配置，直到 Mihomo API 鉴权就绪
才释放，因此同用户进程若试图在 verify → runas 之间替换文件或路径，只会让
启动 fail-closed，而不能把未经验证的内容带进管理员进程。

**如实说明残余风险**（放在用户可写目录的软件无法完全消除）：

- `runtime\mihomo\config.yaml` 仍是普通权限可写的。mihomo 对 provider
  路径有 home 目录内的安全限制，恶意配置能做的事远小于任意代码，但并非零；
- 若系统不允许绑定 Job，强行结束 FLY 有可能留下提权内核。此时启动前的端口检查会提示占用，请先在任务管理器里核对路径并关闭残留的 FLY 内核。

## 隐私与安全

- FLY 没有账号后端，不上传你的订阅 URL 或凭据；
- Mihomo 控制端口仅监听 `127.0.0.1` 并使用随机本地 secret；
- 进程成功绑定 Windows Job Object 后，主程序退出时 Windows 会终止内核。绑定失败会记录原因，正常停止仍会使用进程句柄；
- 应用目录内的订阅、运行状态和本机内核文件不会被打入发布包；
- 局域网优先直连。未命中分流规则的连接最终走 `MATCH,DIRECT`。

## 发布与验证

在 Windows 下运行 `scripts\BUILD_LAUNCHER.ps1`，本地和 CI 都调用 `scripts/build_launcher.py`。生成的文件放在 `dist/`。旧入口 `scripts\MAKE_RELEASE_ZIP.ps1` 还会将完整更新包和校验文件复制到项目上级目录。

| 文件 | 用途 |
|---|---|
| `launcher.exe` | 首次安装，含 Python 运行时、应用和固定版本的内核归档 |
| `FLY-update.zip` | 完整更新，含 `launcher.exe.new`，兼容旧启动器 |
| `FLY-app-<runtime_id>.zip` | 不含启动器和内核。仅当正在运行的启动器标识匹配时自动选用 |
| `*.zip.sha256` | 对应更新包的 SHA-256 |

修改 `main` 上的 `VERSION` 会触发发布工作流。工作流先测试和打包，再为启动器及两个更新包生成 GitHub 构建来源证明，最后自动生成发布说明。修改启动器、固定内核、打包脚本或 Python 依赖时需要使用完整更新。新增动态导入等静态分析无法识别的依赖时，应同步更新打包脚本。

SHA-256 可以发现文件损坏。要独立检查产物是否由本仓库的主分支发布工作流生成，使用已登录的 GitHub CLI 执行以下命令。将文件名改成下载的 ZIP 也可以验证对应的更新包。

```powershell
gh attestation verify .\launcher.exe --repo etg227/FLY --signer-workflow etg227/FLY/.github/workflows/release.yml --source-ref refs/heads/main
```

启动器默认检查版本和 SHA-256。若需要每次更新时强制验证构建签名，在 PowerShell 中指定可信的 GitHub CLI 路径后启动。启用后，如果验证失败、工具不可用或发布缺少证明，本次更新将终止，保留旧版本。该设置只影响此次启动及其子进程。

```powershell
$env:FLY_ATTEST_GH = (Get-Command gh.exe -CommandType Application).Source
.\launcher.exe
```

构建来源证明与 Windows Authenticode 代码签名是两种不同的验证方式。未生成证明的旧版本无法使用上述命令验证。

## 免责声明

本项目仅供学习与合法的选择性分流用途。使用者需自行提供并运营合法合规的网络接入，并遵守所在地法律法规及所访问服务的条款。

## License

项目代码以 [MIT 协议](LICENSE) 开源。

Mihomo 是独立项目。独立启动器内含从 [MetaCubeX 官方发布页](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.35) 获取并校验的固定版本归档。其许可与对应源码见 [Mihomo v1.19.35](https://github.com/MetaCubeX/mihomo/tree/v1.19.35)。

# FLY

**FLY 是一个开源的 Mihomo 选择性代理 / 策略分流前端。**

面向已经拥有自己的 Clash/Mihomo 订阅或自建节点、只希望**特定的区域限定应用、游戏或网站**走日本线路的用户。凡是未命中所选配置的流量，一律通过 `MATCH,DIRECT` 走用户自己的正常本地网络。

FLY **不提供代理节点、VPS、会员、账号、付费、兑换码或任何网络服务**。

## 为什么做 FLY

普通代理客户端也能分流，但用户往往要自己理解规则语法、进程匹配和 TUN 行为。FLY 把这些封装成可复用的配置（profile）：

```text
PC
└─ FLY / Mihomo
   ├─ 碧蓝幻想 / DMM / 勾选的应用 → FLY-JP
   └─ 其余全部流量                → DIRECT
```

目标是**正确的选择性分流**，而不是承诺把低质量节点变快。

## 主要特性

- **显式分流，DIRECT 兜底**
  - 只有域名、关键词、IP/CIDR、进程、端口的显式匹配才会走 `FLY-JP`；
  - 未命中的流量永远落到 `MATCH,DIRECT`；
  - **唯一例外**：明确标注「整浏览器」的配置（见下文）。
- **通用分流配置**
  - 配置不限于游戏；内置/社区配置在 `rules\` 目录；
  - 私人自定义配置存放在 `private\custom_profiles.json`，永不提交。
- **按服务测速选线**
  - 每个配置可声明 `latency_test_urls`；
  - 手动勾选的内置配置如有测速地址，选线和保活都要求这些地址全部可达，按其中最慢的响应评估延迟；
  - 没有必测地址时使用通用 204 端点。自定义网站仅参与排序，常用服务总开关不会额外增加必测地址。
- **多订阅容灾**
  - 可填多条 Clash/Mihomo 订阅（设置里每行一个）：全部节点合并进同一选择池，一家的节点挂了，自动选线/看门狗会直接切到另一家的日本节点；
  - 启动前逐条探测订阅可用性：拉不下来的订阅若有本地缓存则用缓存启动，无缓存则跳过并在日志说明 —— 单条订阅故障永远不会阻塞启动。
- **流量监控**
  - 订阅模式下自动查询机场返回的 `subscription-userinfo`（剩余/总量/到期），以进度条显示，多条订阅分别显示，低于 10% 变红提醒；
  - 加速运行时每 2 秒刷新实时上下行速率曲线；
  - 「用量统计」分开统计**走日本节点**和**直连**的流量（本次 / 今日 / 本月 + 近 7 天柱状图），只保存在本机 `runtime\usage.json`。
- **界面记忆与系统托盘**
  - 重启后恢复上次勾选的分流配置、窗口位置/大小和所在页面；
  - 关闭或最小化窗口时收进系统托盘（右下角通知区域），加速在后台继续；单击托盘图标打开窗口，右键菜单可一键加速 / 换节点 / 停止 / 退出；可在设置里关闭此行为；
  - 再次双击 FLY 会直接唤出已在运行的窗口。
- **诊断日志**
  - 所有运行日志（含内核输出）同步写入 `runtime\fly.log`（超 2MB 自动轮转为 fly.log.1），反馈问题时附上该文件即可。
- **出口稳定（防风控）**
  - 记住上次使用的节点，只要它存活且延迟不超过阈值（默认 1000ms，可在设置中调整）就沿用；
  - 每分钟检测一次，连续 3 次失败时尝试换线。内核短时间内连续报告实际连接失败时会立即尝试换线，若无可用备用节点则停止加速。
- **更安全的更新**
  - 不从可变的 `main` 分支或第三方镜像下载程序代码；
  - 只下载 GitHub Release 资产，按文件名验证 SHA-256，并检查包内版本与发布标签；
  - 启用构建签名验证后，缺少有效来源证明时会跳过更新。验证设置见下文；
  - 更新失败会回滚。若回滚也失败，启动器会保留备份，等下次启动重新恢复。更新不会替换 `private/`、`core/` 或 `runtime/`。

## 分流选择器

一个配置可包含以下任意组合：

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

### 进程类配置

包含 `processes` 的配置使用 Mihomo TUN。需要管理员权限时只对内核本体弹 UAC（见「UAC 信任边界」），FLY 程序自身保持普通权限；进程匹配会把该进程的全部流量送入代理组。

### 纯域名配置

若所选配置都不需要 TUN，FLY 会临时把 Windows 系统代理指向本地 Mihomo 混合端口。这**不**意味着浏览器被全局代理：Mihomo 仍按显式规则分流，未命中的请求走 `DIRECT`。停止时自动还原系统代理，异常退出后下次启动也会自动恢复。

### 整浏览器配置（显式例外）

DMM/FANZA 这类平台的页游本体从各游戏厂商自己的服务器/CDN 加载，域名无法穷举。为此保留一种**明确标注、勾选才生效**的配置：`full_browser: true`。

- 勾选后使用 TUN 匹配支持的浏览器进程，浏览器的非局域网流量走日本线路。其他使用系统代理的应用仍按各自规则分流；
- 界面上此类配置带「整浏览器」标签，玩完请停止加速；
- 内置的「DMM / FANZA」仍是窄域名配置；需要玩站内页游时勾选「DMM / FANZA 页游（整浏览器）」。

## 安装

### Release 版本

从 [GitHub Release](https://github.com/etg227/FLY/releases/latest) 下载 `launcher.exe`，放入可写的独立文件夹运行。

1. 首次启动从启动器内置包释放程序、规则和固定版本的 Mihomo 归档，校验后启动。无需安装 Python，离线也能打开界面。
2. 后续启动时检查发布版本。兼容时仅更新程序和规则，启动器或运行依赖变化时使用完整更新包。离线时继续使用已有版本。
3. 在「设置」中填写订阅或本地节点，再到「分流配置」选择目标。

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
**`v1.19.31 / mihomo-windows-amd64-v1-v1.19.31.zip`**。

内核采用 fail-closed 的固定信任链：

- 只从官方 GitHub Release 下载这一份精确 asset，不使用第三方镜像；
- 程序内固定该 zip 的 SHA-256：
  `d89c9bd746e8aacff89b2edf674813e25e8bd2dc565f4e12dc3b4526dd2b3177`；
- 下载后必须先通过固定 SHA-256，才允许解压；
- 已验证 zip 会保留为 `core\mihomo-verified.zip`；
- 每次真正执行 `mihomo.exe` 之前，FLY 会把当前 exe 与可信归档里的 exe 做内容校验；
- 完整性校验本身不会先执行 `mihomo.exe`，因此未知/被替换的 exe 不会因为“验证版本”而获得执行机会；
- 如果 exe 被杀软隔离、删除或修改，而可信归档仍正常，FLY 会直接离线恢复，不需要重新下载。

### 内核下载不了怎么办

可以手动下载**精确文件**：

<https://github.com/MetaCubeX/mihomo/releases/download/v1.19.31/mihomo-windows-amd64-v1-v1.19.31.zip>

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

## 内置配置

**游戏 / 平台：**

- Granblue Fantasy（碧蓝幻想）
- 艦これ
- DMM / FANZA（窄域名入口）
- DMM / FANZA 页游（整浏览器，显式可选）
- ウマ娘（DMM版）
- NIKKE

**需单独勾选的服务**

- Discord 使用进程级 TUN 覆盖语音。
- Spotify 同时覆盖 Windows 客户端 `Spotify.exe` 和网页版，包含登录、封面和音频域名。使用共享 CDN 时只匹配 Spotify 的专用主机名。选中后需要 TUN，系统可能弹出 Mihomo 的 UAC 授权窗口。

只想加速 Spotify 时，在「分流配置」关闭「默认加速常用服务」，取消其他选项，仅勾选 Spotify，然后点击「一键加速」。调整选项后需要再点一次「一键加速」。

**常用服务（默认加速，无需勾选）：**

- Twitter / X
- YouTube（含 Google 登录链路）
- Google 全家桶
- Telegram（域名 + 官方公布的 MTProto IP 段）
- Pixiv

以上服务由「默认加速常用服务」总开关控制（默认开启）：只要点了一键加速，它们就自动生效，不占勾选项。规则文件里对应 `always_on: true` 字段。Discord 和 Spotify 不受这个开关控制。

提示：视频/图片类服务（YouTube、Pixiv 等）流量消耗大，会明显加快订阅流量的消耗；打游戏时若不想让它们分走节点带宽，可临时关掉总开关再点一键加速。

## 添加自己的加速网站

小众/个人需求不进仓库 —— 在「分流配置」页点「**添加加速网站**」，**粘贴一个网址即可**：自动生成分流配置（`www.` 开头的网址会覆盖整个站点；其他子域名只匹配该子域名本身；直接填 IP 的网址按 IP 分流），立即出现在分流列表（带「自定义」标签），支持删除；需要更精细的规则（关键词/IP 段/进程等）可在同一窗口点「高级编辑 (JSON)」。自定义网站的首页只作为**优先**测速目标：能打开它的节点会被优先选中，但首页不响应测速（只支持 http、加载慢、屏蔽探测等）不会导致加速无法启动。所有自定义内容只保存在本机 `private\custom_profiles.json`，永不提交、永不上传。

配置分三层：

| 层级 | 位置 | 行为 |
|---|---|---|
| 常用服务 | `rules\`（`always_on`） | 总开关默认开，一键加速自动生效 |
| 内置游戏、平台及可选服务 | `rules\` | 出现在勾选列表 |
| 用户自定义 | `private\custom_profiles.json` | 填网址即加，本机独有 |

## 社区配置

想贡献配置：面向大众的需求提 PR 到 `rules\`；个人/小众站点请直接用应用内的「添加加速网站」，不再收录进仓库。规则尽量收窄，不要使用兜底规则（整浏览器类配置需说明理由）。用户自行添加的站点由第三方运营，请遵守所在地法律与站点条款。

私人实验请用「添加加速网站」里的「高级编辑 (JSON)」，内容保存在 `private\custom_profiles.json`，不会被提交。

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

Mihomo 是独立项目。独立启动器内含从 [MetaCubeX 官方发布页](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.31) 获取并校验的固定版本归档。其许可与对应源码见 [Mihomo v1.19.31](https://github.com/MetaCubeX/mihomo/tree/v1.19.31)。

# FLY Android 1.1.2 测试说明

## 手机验证

1. 先停止原版加速，保留原版和原配置。旁装“FLY 测试”后，在手机本地重新导入同一份订阅，授予 VPN 权限。两版的配置相互独立。
2. 选择 Chrome，按原来勾选 DMM / FANZA、DMM / FANZA 页游、NIKKE 和常用服务，使用同一个日本节点。点首页“网页检测”，选 DMM / FANZA，在 Chrome 停留 12 秒，再回到 FLY 等待检测结果。记录页面是否实际打开。
3. 如果仍失败，停止加速，在设置的“网络兼容性”里打开“使用系统协议栈”。网络、节点和目标都保持一致，重新连接再测。两个模式都使用这次修复的 DNS 配置。
4. 如果还要单独验证直连，关闭“DMM / FANZA 页游”并确认 Chrome 没有在应用列表中被整应用选中，保留 DMM 域名规则。重新连接后用 Chrome 打开原本可直连、未被规则命中的普通网页，再测 DMM。

## 判读结果

- 节点测速由内核直接请求目标，启动时在建立 TUN 之前完成。已连接表示 VPN 已建立，浏览器能否加载页面需单独判断。
- 诊断日志的 [TUN] 记录本次选用的协议栈，以及网页检测期间浏览器的 TCP、UDP 归属查询次数。计数不等于数据包数或网页访问次数。零次也可能来自缓存、连接复用或系统未提供进程信息。
- [WEB] 汇总节点探测、目标走向和是否收到数据。一次检测涉及多条连接，收到数据也不代表页面完整加载。若仍异常，只需提供两种模式的 [TUN]、[WEB] 和同时段相关的 [MIHOMO] 报错。请遮盖订阅、令牌、个人域名、节点地址等信息。

## 代码与构建

- MihomoConfigBuilder.kt 移除了未接入 Android DNS 更新回调的 system 直连配置。直连复用原有 DoH，节点服务器的解析配置不变。使用内网专用域名时，公共 DoH 可能无法解析。
- FlyVpnService.kt 默认启用 gVisor，设置中可切回 System。未改变 Android 应用白名单、域名规则、未命中时的 DIRECT 策略和节点选择。
- 原工程的 AAR 及其 SHA-256 校验保留。版本使用 JDK 17、Android SDK 36 和 Gradle Wrapper。Windows PowerShell 在工程根目录执行以下命令以构建旁装版。

```powershell
.\gradlew.bat -PflyDiagnostic=true testDebugUnitTest assembleDebug
```

旁装版包名为 com.etg227.flyapp.diagnostic。去掉 -PflyDiagnostic=true 即按原包名构建。覆盖原版需要使用原来的签名密钥，源码包未包含任何私钥。

# LingoSpeak for Windows

在 Windows 工作台上使用已授权的安卓设备，进行读课、连续播放、定时练习和经验统计。支持按设备独立投屏。请先确认所在组织和课程允许使用自动化。

**[下载 LingoSpeak.exe](https://github.com/sagitn/lingospeak-windows/releases/latest/download/LingoSpeak.exe)** · [版本记录与 SHA-256 校验值](https://github.com/sagitn/lingospeak-windows/releases)

## 首次打开

1. 使用 Windows 10/11 x64（系统自带或已启用 .NET Framework 4.8），预留约 1 GB 空间。下载并双击 `LingoSpeak.exe`。内含独立 Python、ADB、scrcpy、OCR 模型及依赖。无需管理员权限、Git、Scoop 或另装 Python。
2. 首次启动会在 `%LOCALAPPDATA%\LingoSpeak` 解包和自检。Windows 通知区域会出现蓝色图标，可能收在「显示隐藏的图标」里。双击图标或再次打开 EXE 进入[本机工作台](http://127.0.0.1:19292/)。关闭网页后定时任务仍会执行。右键图标可设置登录时自动启动、检查更新或退出。
3. 用数据线连接已解锁的安卓设备，启用 USB 调试并在设备上确认这台电脑。也可以在「设备管理」配对无线调试。部分机型需要厂商 USB 驱动。首次使用请在设备上打开企业微信，登录并确认工作台有 Lingo Speak 入口，按需确认麦克风授权。
4. 在网页选择设备。读课时让电脑扬声器靠近手机麦克风。确认录音开始才播放；明确的评分失败最多补点两次，连续失败会重开小程序。如果点击被取消，会重新定位工作台入口，最多尝试三次。重新进入后核对原账号，无法确认就保留进度并停止。整章连续三轮没有新增评分会暂缓，其他章节完成后再补读。达到每日评分上限后停止。连续播放可以设置新增经验目标。

## 更新与恢复

**从 v1.0 控制台版升级**：结束任务并关闭旧后台，用新版 EXE 替换旧文件，保持原来的启动参数和数据目录。仅更新应用脚本无法更换托盘启动器。

启动时检查本仓库 `main/stable.txt`，之后每 30 分钟检查一次，关闭网页也有效。右键托盘图标或点击网页底部的版本号可查看状态、手动检查更新。新版通过签名、文件摘要和运行自检后自动启用；读课、播放或定时队列运行中会等到任务结束。有无限播放任务时，可在方便时手动停止播放以完成切换。更新只重启工作台，保留进度和独立投屏。

应用文件从对应的 Git 标签获取，依赖从清单指定的上游下载。按 SHA-256 复用内置文件和本地缓存，只下载有变化的文件。网络异常或验证失败时保留当前版本。可在本机回退到上一个托盘版，自动检查会跳过刚退回的版本。更新不会覆盖 `data`。启动器本身如需更换，发行说明会明确提示。

命令行维护前先退出托盘。图形程序默认没有控制台；可在 PowerShell 通过 `Start-Process .\LingoSpeak.exe -ArgumentList '--check' -Wait -PassThru` 查看退出码，详情见数据根目录的 `launcher.log`。

| 命令 | 用途 |
|---|---|
| `.\LingoSpeak.exe --check` | 查看本机和线上版本 |
| `.\LingoSpeak.exe --update` | 检查、应用更新并退出 |
| `.\LingoSpeak.exe --offline` | 跳过联网检查，使用本地版本 |
| `.\LingoSpeak.exe --offline --self-test` | 离线自检，不连接手机、不读课 |
| `.\LingoSpeak.exe --rollback` | 切回上一个托盘版并退出，可用 `--update` 主动重试 |
| `.\LingoSpeak.exe --portable` | 改用 EXE 同目录的 `LingoSpeak.local`；后续运行或更新也要带此选项 |
| `.\LingoSpeak.exe --open` | 启动托盘并打开工作台 |
| `.\LingoSpeak.exe --no-browser` | 保持静默，即使再次启动也不打开浏览器 |
| `.\LingoSpeak.exe --lan` | 允许局域网通过电脑的内网 IPv4 地址访问。无密码、无加密，仅在可信网络使用，勿映射到公网 |

请先关闭本程序的旧窗口再重新启动。若端口被其他服务占用，可先设置 `$env:LINGO_WEB_PORT='19293'`。多台电脑分别运行，各自保存进度。请避免同时操作同一设备或账号。

## 代理域名

1. 在可信网络中使用 `--lan` 启动。只允许可信设备和代理服务器访问工作台端口。在反向代理上配置 HTTPS、登录验证和转发，保留外部 `Host`，将请求转到这台电脑的工作台端口（默认 `19292`）。不要直接把工作台端口开放到公网。
2. 从本机或内网打开工作台，点击页面底部的「代理域名」。填写 `reader.example.com:8443` 或 `https://reader.example.com:8443/`，点击「添加域名」。省略端口时使用 HTTPS 默认端口 443。每台电脑独立保存，可添加多个域名。已启用 `--lan` 时立即生效。
3. 可在列表中修改或移除地址。当前访问的域名受保护：先添加新地址并验证可以登录，再从新地址或内网移除旧地址。此设置仅管理工作台接受的域名，不会修改 DNS、证书或反向代理配置。

## 隐私和网络

- 默认仅监听本机。设备标识、账号、运行历史、调试截图、日志、缓存和设置留在本机。不要把 `data` 或整个便携目录上传到 Git。需要备份时，停止任务并关闭后台后复制 `data`。
- 更新只请求公开的清单和文件。GitHub 及下载源能看见普通下载请求的 IP 等网络信息。更新器不上传设备列表、账号、课程或使用记录。
- 读课会通过 Edge TTS 在线合成所读文本，企业微信及课程自身的登录、录音、评分使用其在线服务。`--offline` 跳过软件自动更新检查。程序会操作设备界面、设置屏幕方向，并尝试为企业微信授权录音。仅连接自己有权管理的设备。
- 默认不使用 root 或申请媒体、通讯录权限。旧部署兼容选项仅在本机 `host.json` 显式启用时生效。此文件可指定数据目录、运行程序和局域网访问策略，勿使用他人提供的配置。
- 自动更新使用独立 RSA 签名和文件 SHA-256。EXE 没有 Windows Authenticode 证书，可在运行前用 `Get-FileHash .\LingoSpeak.exe -Algorithm SHA256` 与发行页比对。请从本仓库 Releases 下载。

## 源码和依赖

`app/` 为应用源码，`Launcher.cs` 和 `Tray.cs` 负责启动、托盘及更新，`ReleaseKey.cs` 仅含验签公钥，`deps.json` 列出每个第三方包的来源及摘要。嵌入的 Python 来自 python.org，工具来自 [scrcpy](https://github.com/Genymobile/scrcpy)，其余 Windows wheel 来自 PyPI。使用 ONNX Runtime DirectML，支持 CPU 推理。第三方组件适用各自许可证，相关文件保留在运行环境的 `python`、`tools`、`site` 和各包的 `.dist-info` 目录内。

自行重建已签名版本时，在 Windows 上使用 Python 3.11+ 和 .NET Framework 编译器，检出对应标签后运行 `python build.py`。输出到 `dist/LingoSpeak.exe`。编译时间等差异会影响 EXE 摘要。修改应用后需要自己的签名密钥、公钥和仓库地址，私钥应始终保存在仓库外。

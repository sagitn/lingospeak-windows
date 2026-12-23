# LingoSpeak for Windows

在 Windows 工作台上使用已授权的安卓设备，进行读课、连续播放、定时练习和经验统计。支持按设备独立投屏。请先确认所在组织和课程允许使用自动化。

**[下载 LingoSpeak.exe](https://github.com/sagitn/lingospeak-windows/releases/latest/download/LingoSpeak.exe)** · [版本记录与 SHA-256 校验值](https://github.com/sagitn/lingospeak-windows/releases)

## 首次打开

1. 使用 Windows 10/11 x64（系统自带或已启用 .NET Framework 4.8），预留约 1 GB 空间。下载并双击 `LingoSpeak.exe`。内含独立 Python、ADB、scrcpy、OCR 模型及依赖。无需管理员权限、Git、Scoop 或另装 Python。
2. 首次启动会在当前 Windows 用户的 `%LOCALAPPDATA%\LingoSpeak` 解包和自检。保留控制台窗口，浏览器会打开 [本机工作台](http://127.0.0.1:19292/)。关闭窗口前先停止读课和播放。定时任务需要后台保持运行。
3. 用数据线连接已解锁的安卓设备，启用 USB 调试并在设备上确认这台电脑。也可以在「设备管理」配对无线调试。部分机型需要厂商 USB 驱动。首次使用请在设备上打开企业微信，登录并确认工作台有 Lingo Speak 入口，按需确认麦克风授权。
4. 在网页选择设备。读课时让电脑扬声器靠近手机麦克风。确认录音开始才播放；明确的评分失败最多补点两次，连续失败会重开小程序。整章连续三轮没有新增评分会暂缓，其他章节完成后再补读。达到每日评分上限后停止。连续播放可以设置新增经验目标。

## 更新与恢复

每次打开会从本仓库 `main/stable.txt` 检查一次签名清单。只有已签名的正式版本才会安装。应用文件从对应的 Git 标签获取，依赖从清单指定的上游下载。按 SHA-256 复用内置文件和本地缓存：只改网页或脚本时只下载有变化的文件。网络异常、签名不符、文件校验失败或新版自检失败时保留当前版本。更新不覆盖 `data`。新版本启动器本身如需更换，发行说明会明确提示。

在 EXE 所在文件夹打开 PowerShell，可选：

| 命令 | 用途 |
|---|---|
| `.\LingoSpeak.exe --check` | 查看本机和线上版本 |
| `.\LingoSpeak.exe --update` | 检查、应用更新并退出 |
| `.\LingoSpeak.exe --offline` | 跳过联网检查，使用本地版本 |
| `.\LingoSpeak.exe --offline --self-test` | 离线自检，不连接手机、不读课 |
| `.\LingoSpeak.exe --rollback` | 切回上个版本并退出，自动跳过刚退回的版本。可用 `--update` 主动重试 |
| `.\LingoSpeak.exe --portable` | 改用 EXE 同目录的 `LingoSpeak.local`；后续运行或更新也要带此选项 |
| `.\LingoSpeak.exe --no-browser` | 启动后台但不打开浏览器 |
| `.\LingoSpeak.exe --lan` | 允许局域网通过电脑的内网 IPv4 地址访问。无密码、无加密，仅在可信网络使用，勿映射到公网 |

请先关闭本程序的旧窗口再重新启动。若端口被其他服务占用，可先设置 `$env:LINGO_WEB_PORT='19293'`。多台电脑分别运行，各自保存进度。请避免同时操作同一设备或账号。

## 隐私和网络

- 默认仅监听本机。设备标识、账号、运行历史、调试截图、日志、缓存和设置留在本机。不要把 `data` 或整个便携目录上传到 Git。需要备份时，停止任务并关闭后台后复制 `data`。
- 更新只请求公开的清单和文件。GitHub 及下载源能看见普通下载请求的 IP 等网络信息。更新器不上传设备列表、账号、课程或使用记录。
- 读课会通过 Edge TTS 在线合成所读文本，企业微信及课程自身的登录、录音、评分使用其在线服务。`--offline` 仅跳过软件更新。程序会操作设备界面、设置屏幕方向，并尝试为企业微信授权录音。仅连接自己有权管理的设备。
- 自动更新使用独立 RSA 签名和文件 SHA-256。首发 EXE 没有 Windows Authenticode 证书，可在运行前用 `Get-FileHash .\LingoSpeak.exe -Algorithm SHA256` 与发行页比对。请从本仓库 Releases 下载。

## 源码和依赖

`app/` 为应用源码，`Launcher.cs` 为启动和更新逻辑，`ReleaseKey.cs` 仅含验签公钥，`deps.json` 列出每个第三方包的来源及摘要。嵌入的 Python 来自 python.org，工具来自 [scrcpy](https://github.com/Genymobile/scrcpy)，其余 Windows wheel 来自 PyPI。使用 ONNX Runtime DirectML，支持 CPU 推理。第三方组件适用各自许可证，相关文件保留在运行环境的 `python`、`tools`、`site` 和各包的 `.dist-info` 目录内。

自行重建已签名版本时，在 Windows 上使用 Python 3.11+ 和 .NET Framework 编译器，检出对应标签后运行 `python build.py`。输出到 `dist/LingoSpeak.exe`。编译时间等差异会影响 EXE 摘要。修改应用后需要自己的签名密钥、公钥和仓库地址，私钥应始终保存在仓库外。

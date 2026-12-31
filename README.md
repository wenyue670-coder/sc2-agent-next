# SC2 Agent Next

**《星际争霸 II》本地指挥台。** 引擎负责运营和进攻，你可以接管小队、用中文下令，或让大模型参与决策。

我已经停止维护这个项目，源码和预览版留在这里，供大家试用和参考。接着改之前，建议先看一眼[已知问题](#已知问题)。

[![下载 Windows 一键启动包（64 位，59.6 MB）](docs/media/download-windows.svg)](https://github.com/wenyue670-coder/sc2-agent-next/releases/download/v0.2.0a3/SC2-Agent-Next-0.2.0a3-Win64.zip)

**[直接下载 ZIP](https://github.com/wenyue670-coder/sc2-agent-next/releases/download/v0.2.0a3/SC2-Agent-Next-0.2.0a3-Win64.zip)**　·　Windows 10 / 11 x64　·　[v0.2.0a3 预览版说明与校验值](https://github.com/wenyue670-coder/sc2-agent-next/releases/tag/v0.2.0a3)

准备好《星际争霸 II》和一张本地 1v1 地图。右键 ZIP 选「全部解压」，双击 `SC2 Agent Next.exe`，浏览器会自动打开指挥中心。**无需另装 Python，本地对局无需 API 密钥。**

[安装](#安装) · [第一局](#开始第一局) · [指挥中心](docs/COMMAND.md) · [模型](#模型可选) · [实战对照](docs/MATCHES.md) · [架构](docs/ARCHITECTURE.md)

[![SC2 Agent Next 实战演示。人族对阵困难虫族，点击下载一分钟实战视频](docs/media/cover.jpg)](https://github.com/wenyue670-coder/sc2-agent-next/raw/refs/heads/main/docs/media/demo.mp4)

**[下载 1 分钟实战 · MP4 · 8.84 MiB](https://github.com/wenyue670-coder/sc2-agent-next/raw/refs/heads/main/docs/media/demo.mp4)**　`00:15` 接敌后撤　`00:20` 战术图　`00:31` 调整兵种　`00:46` 攻入主矿

**游戏时间 03:47**，第一波步兵在虫族基地外遇阻。引擎下令撤退，把下一波的集结目标从 8 人提高到 13 人。第二次后撤后，兵营继续补兵，重工厂优先出坦克。人族在 **09:30** 获胜。

这场 Acropolis LE 对局由本地规则全程指挥，未调用模型。演示用玩家视角加速剪辑，穿插同局指挥中心回放，静音并附中文字幕。另见[本地引擎与 DeepSeek 的四组对照](docs/MATCHES.md)。

## 同一秒的两个视角

| 原生镜头 · 08:17 | 战术图 · 08:17 |
| :--- | :--- |
| [![原生镜头下，步兵与坦克攻入虫族主矿](docs/media/native.png)](docs/media/native.png) | [![战术图上，主力在右下角作战，援军正从左上方赶来](docs/media/tactical.png)](docs/media/tactical.png) |
| 看前线交火，核对坦克和步兵的位置。 | 看全图兵力，选中编组，用 M 移动、A 攻击。 |

点击图片查看原图。两张图均由本局数据在指挥中心回放生成。看右侧的「执行回执」，就能分清指令是刚刚提交、已被替换，还是已收到游戏响应。

## 能做什么

SC2 Agent Next is a local StarCraft II command center for matches against the built-in computer. Take over a squad, let rules run the match, or invite an LLM to advise. The interface and examples are in Chinese.

| 你想做的事 | 操作 | 去哪里确认结果 |
| --- | --- | --- |
| 观察自主推进 | 选人族、持续步兵进攻，开启自动运营 | 看生产队列、集结人数、前线与回防状态 |
| 接管一支部队 | 选择单位，按 M 移动或 A 攻击，再点击战术图 | 核对目标坐标、执行回执和单位实际位置 |
| 用中文安排任务 | 在本局指挥中输入分工，检查理解结果并确认 | 核对受控单位、任务进度和归还状态 |
| 让模型参与指挥 | 在 AI 研判中预览建议，或显式开启委托 | 分别查看请求、接纳和现场确认记录 |

人族持续步兵进攻是这版的主要实测路线。其他种族有数据和策略支持，自动运营与战术覆盖范围各不相同。推荐先在本地电脑对局中试用。

## 安装

### Windows 一键启动包

1. 用战网更新《星际争霸 II》，正常启动一次后退出。把解压好的 1v1 地图（`.SC2Map`）放到游戏安装目录下的 `Maps` 文件夹。
2. [下载 Win64 压缩包](https://github.com/wenyue670-coder/sc2-agent-next/releases/download/v0.2.0a3/SC2-Agent-Next-0.2.0a3-Win64.zip)并全部解压。保留同级的 `runtime` 文件夹，双击 `SC2 Agent Next.exe`。若找不到游戏，选择包含 `Versions` 和 `Support64` 的安装目录。
3. 等浏览器自动打开，直接跳到[开始第一局](#开始第一局)。误关网页时可以在启动器里点「打开指挥中心」。

启动器需要 .NET Framework 4.8，尚未进行代码签名，Windows 可能提示未知发布者。包内不含游戏、地图或独立桌面 HUD。

### 从源码运行

推荐 Windows、PowerShell 7.4+、CPython 3.12。实战需要玩家自己的 SC2 客户端和本机可用的 1v1 地图。仓库中的游戏画面仅用于演示，不含客户端、地图包、原生贴图或游戏回放文件。基础运行不要求 API 密钥。

在解压后的项目根目录运行以下 PowerShell 命令。若使用 Git，请先进入克隆得到的目录。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -c requirements/constraints-win-py312.txt -e ".[api,driver]"
```

默认安装位置为 `C:\Program Files (x86)\StarCraft II`。若游戏装在其他位置，请先将当前终端的 `SC2PATH` 指向实际安装根目录。非默认路径示例为 `$env:SC2PATH = 'D:\Games\StarCraft II'`。

```powershell
.\.venv\Scripts\python.exe main.py check
.\browser\command_runtime\launch.ps1 -PlanOnly
```

第二条命令只检查启动参数和本地文件。确认无误后，先关闭已开的游戏客户端，执行以下命令并保持终端开启。

```powershell
.\browser\command_runtime\launch.ps1 -Difficulty medium
```

用默认端口从源码启动时，打开[新版指挥中心](http://127.0.0.1:8000/static/command/index.html)。一键启动包遇到端口占用会自动换端口，请使用启动器打开的页面。

## 开始第一局

1. 在指挥中心选择「对局管理」。默认预选 Acropolis LE，若本机没有这张图，选择已安装的标准 1v1 地图。
2. 用人族对阵电脑虫族，保留「持续步兵进攻」和「自动运营」。点击「启动对局」，等游戏时钟和资源数值更新。
3. 在「原生」和「战术图」之间切换。收到有效的本局画面后可查看玩家视角。镜头暂不可用时仍可使用战术图。
4. 换局时在「对局管理」里点「停止对局」。结束使用时，在启动器里点「停止服务」。从源码运行的用户请退出本地服务，等启动脚本完成清理。

[经典 SC2 指挥舱](http://127.0.0.1:8000/) 和 [HUD](http://127.0.0.1:8000/hud) 仍然可用。它们与新页面控制同一局，建议仅用一个页面发令。经典桌面入口的安装见[本机使用说明](docs/LOCAL_PLAY.md)。

## 模型可选

一键启动包可在启动器中打开「模型设置」。从源码按默认端口启动时，打开[连接设置](http://127.0.0.1:8000/setup)，填写兼容接口的服务地址、模型名和密钥，保存后重启。也可以用进程环境变量 `OPENAI_BASE_URL`、`LLM_MODEL` 和 `OPENAI_API_KEY`。不要把密钥写进源码或问题报告。

启用外部模型会将相关指挥文本、战况摘要或候选项发送给选定服务，可能产生费用。自动委托需要在页面上确认开启。战况变化时，引擎可拒绝过时建议。详见[界面与回退](docs/COMMAND.md)和[隐私说明](SECURITY.md)。

## 已知问题

如果有人接手，我建议先看前两项。

- **升级 `burnysc2` 可能影响原生画面和外部客户端连接。** [画面推流](browser/command_runtime/stream.py)绕过了 `driver/`，直接替换了 `burnysc2` 的私有方法 `Client._execute`。[外部客户端适配](driver/external_sc2.py)也改写了进程的启动和清理逻辑。[架构测试](tests/architecture/test_imports.py)对 SDK 导入的限制只覆盖了 `game/`，漏掉了推流这条路径。建议把推流适配移到 `driver/`，由 `core/` 接入，再补上导入检查和兼容性测试。

- **同一句中文指令，两个入口可能理解得不一样。** [经典指挥舱](agent/intent_heuristics.py)和[新版指挥中心](agent/local_preview.py)各有一套处理否定和分句的规则，改一边容易漏掉另一边。可以让两个入口共用一组测试。比如输入「先别进攻，等援军到了再打」，先检查两边会不会把它当成立即进攻的命令。

- **有些函数管得太多。** [真机驱动](driver/real_game_port.py)把指令分发、单位映射和调试逻辑放在同一个工厂函数里。[战役推进](core/campaign.py)的 `Campaign.update()` 既判断局势，又改写战役状态。可以先拆出局势判断，单独写测试。拆驱动时要保留 SDK 的延迟加载，否则没装 `burnysc2` 可能连模块都导入不了。

- **目录名容易把人带错路。** [`planner/`](planner/) 推算经济和生产时间线，[`planning/`](planning/) 才负责战役和任务规划。前者改叫 `projection/` 会清楚得多。[`core/`](core/) 里的配置、进程管理、对局主循环和指令处理也值得分开整理。

那我为什么不修？

**懒得修了。**

## 开发与离线验证

不启动游戏也能检查引擎逻辑、页面资源和调度规则。建议安装 Node.js 22.12+ 以覆盖前端测试。在上面创建的环境中运行以下命令。

```powershell
.\.venv\Scripts\python.exe -m pip install -c requirements/constraints-win-py312.txt -e ".[dev,api,driver]"
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools/benchmark.py --offline --frames 11 --out artifacts/bench-offline.json
```

- [贡献流程](CONTRIBUTING.md)和[架构决策](docs/adr/README.md)说明如何检查改动。云端工作流仅供手动触发。
- [历史验证快照](docs/STATUS.md)记录生成时的工程状态。最新试验的配置和适用范围见[实战观察](docs/MATCHES.md)。
- [变更记录](CHANGELOG.md) · [功能范围](SCOPE.md) · [MIT 许可](LICENSE)

本项目为非官方工具，与 Blizzard Entertainment 无隶属关系。项目许可适用于仓库中的项目代码，游戏及其素材归各自权利人所有。

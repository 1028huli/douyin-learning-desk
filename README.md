# 抖音收藏学习工作台

**把抖音收藏整理成学习笔记，找回作品里提到的 GitHub 项目。**

这是一个在本机运行的个人工作台。连接抖音后，可以按收藏日期回看视频和图文，打开原作。配置多模态模型后，工作台会生成中文摘要，并把识别到的 GitHub 仓库关联回推荐它的作品。

[macOS 启动](#macos-启动) · [Windows 启动](#windows-启动) · [Linux 启动](#linux-启动) · [抖音登录](#抖音登录) · [配置模型](#配置模型) · [本地语音转写](#本地语音转写) · [GitHub 查询](#github-查询) · [第一次同步](#第一次同步) · [数据与隐私](#数据与隐私) · [常见问题](#常见问题)

![每日收藏界面，两条示例笔记分别展示了带 GitHub 仓库的技术教程和普通经验分享](docs/images/daily-collections.png)

*工作台实机界面。截图中的收藏、时间和仓库指标均为演示数据。*

## 你可以怎么用

| 想做什么 | 在工作台里怎么做 |
| --- | --- |
| 回顾昨天学了什么 | 打开「每日收藏」，按北京时间查看昨天收藏的作品。每条包含简短摘要、内容分类和原作链接。 |
| 找回视频里一闪而过的仓库 | 用「有 GitHub 项目」筛选收藏。仓库卡和推荐它的作品放在一起，可以直接打开代码，再回看作者的演示。 |
| 挑下一个值得试的工具 | 进入「项目库」，按用途和打开状态筛选，按 Star 数浏览。多条收藏推荐同一仓库时，共用一张卡，保留各自的来源。 |
| 处理只提了名字的项目 | 在「项目待确认」里查看候选仓库，或填入自己确认的 GitHub 地址。核实后，仓库会关联到原收藏。 |

## 快速开始

项目可在 **macOS** 和 **Linux** 上直接运行，**Windows** 可通过 **WSL 2（Ubuntu）** 运行。各平台均使用 Python 3.11 或更新版本，由 uv 安装锁定的依赖。

### macOS 启动

准备 Git 和 uv。如果使用 Homebrew，可运行 `brew install git uv`。在终端执行：

```bash
git clone https://github.com/1028huli/douyin-learning-desk.git
cd douyin-learning-desk
uv sync --frozen
.venv/bin/python -m playwright install chromium
.venv/bin/python app.py
```

以后也可以在 Finder 里双击「启动工作台.command」。

### Windows 启动

使用支持 WSL 图形应用的 Windows 11，或 Windows 10（内部版本 19044 及以上）。首次安装时，在管理员 PowerShell 运行：

```powershell
wsl --install -d Ubuntu-24.04
```

按提示重启并打开 Ubuntu，完成 Linux 用户初始化。如果已有 WSL，先用 `wsl -l -v` 确认 Ubuntu 运行在版本 2，必要时用 `wsl --update` 更新。手机号登录会弹出 Chromium 窗口，需要 WSL 的图形应用支持。[微软 WSL 图形应用指南](https://learn.microsoft.com/windows/wsl/tutorials/gui-apps)

初始化后，在 **Ubuntu 终端**执行下面的 [Linux 启动命令](#linux-启动)。Codex CLI、转写服务和模型文件也按 Ubuntu 环境配置。

### Linux 启动

以 Ubuntu 为例，在终端执行以下命令。手机号登录会弹出 Chromium 窗口，需要桌面图形环境。

```bash
sudo apt update
sudo apt install -y git curl
curl -LsSf https://astral.sh/uv/install.sh | sh
export PATH="$HOME/.local/bin:$PATH"
cd ~
git clone https://github.com/1028huli/douyin-learning-desk.git
cd douyin-learning-desk
uv sync --frozen
.venv/bin/python -m playwright install --with-deps chromium
.venv/bin/python app.py
```

以后打开终端，进入 `~/douyin-learning-desk`，再运行 `.venv/bin/python app.py`。[uv 安装说明](https://docs.astral.sh/uv/getting-started/installation/) · [Playwright 浏览器依赖](https://playwright.dev/python/docs/browsers)

### 打开工作台

在电脑浏览器打开 **[本地工作台](http://127.0.0.1:8732)**。Windows 用户可直接用 Edge 或 Chrome 打开这个地址。保持运行工作台的终端窗口开启，需要退出时按 `Ctrl+C`。

只想浏览收藏和原作链接，完成抖音登录后即可同步。需要中文摘要和项目识别时，再配置多模态模型。处理带语音的视频还需要配置转写。

## 抖音登录

1. 打开「设置 → 抖音收藏」，点击「手机号验证连接」。
2. 在弹出的抖音官方窗口输入手机号和短信验证码。登录后打开收藏页，工作台试读成功就会在本机保存登录会话。
3. 点击「测试收藏读取」，查看最多三条收藏样本及其时间信息。测试失败时，点击「重新登录」更新会话。

已有抖音网页版 Cookie 时，可以展开「手动填写或清除 Cookie」，填写后点击「保存设置」，再测试读取。

## 配置模型

打开「设置 → 多模态分析模型」，按你使用的服务填写。

| 服务商 | 需要配置什么 |
| --- | --- |
| 本机 Codex CLI | 在运行工作台的机器上安装并登录 Codex CLI，确保 `codex` 在 `PATH` 中。可以使用 Codex 默认模型，也可以从列表选择支持图片的模型。 |
| OpenAI 兼容 | 填写 API Key 和支持图片的模型 ID。使用兼容网关时，填写服务商给出的接口基础地址，带上适用的版本路径，例如 `/v1`。 |
| Anthropic | 填写 API Key 和支持图片的模型 ID。使用官方接口时，基础地址可留空。 |

可以点击「读取模型列表」辅助选择，也可以手填模型 ID。点「测试图片识别」会保存这组设置，并验证模型能否读图和返回可用结果。付费 API 由所选服务商计费。

## 本地语音转写

视频分析需要 `ffmpeg` 和 `ffprobe`。按系统安装后，在「设置 → 本地语音转写」选择一种方式。

| 系统 | 安装命令 |
| --- | --- |
| macOS | `brew install ffmpeg` |
| Linux（Ubuntu）或 Windows（WSL 2） | 在 Ubuntu 终端运行 `sudo apt install ffmpeg` |

- **whisper.cpp 命令行**。确保终端能运行 `whisper-cli`，下载适合中文的多语言模型（例如 `ggml-base.bin`），把模型文件的完整路径填入「Whisper 模型文件」。[whisper.cpp 安装与模型下载](https://github.com/ggml-org/whisper.cpp#quick-start)
- **本机转写服务**。先启动服务，再填写完整请求地址和服务使用的模型名，例如 `http://127.0.0.1:8080/v1/audio/transcriptions` 和 `whisper-1`。接口需接收名为 `file` 的 WAV 文件和 `model` 字段，并返回含 `text` 的 JSON。

在 macOS 上点击「测试短音频」可验证转写，按钮会调用系统的 `say` 生成测试音频。Linux 和 Windows（WSL 2）用户可保存设置后，同步并分析一条带语音的视频来验证转写。

## GitHub 查询

工作台查询公开仓库，用仓库简介和 README 生成项目卡。找到明确仓库时会关联到原作，只有项目名时可在「项目待确认」核对候选。

默认使用匿名查询。遇到额度限制时，可以在「设置 → GitHub 查询」点击「获取 Token」，创建个人访问令牌并填入「GitHub Token（可选）」。点击「测试 GitHub」验证连接，然后回到「每日收藏」点「重试 GitHub 查询」处理此前失败的查询。

## 第一次同步

1. **核对收藏时间。** 找一条发布已有一段时间的作品，刚点完收藏就运行「测试收藏读取」。按原作链接定位样本，对照北京时间，选择和实际收藏时间吻合的来源并保存。暂时分辨不出时保留默认值，仍可在「全部收藏」和「时间待确认」查看作品。
2. **开始同步。** 回到「每日收藏」点「立即同步」。首次同步会扫描当前可读取的收藏。配置模型后，工作台会优先分析已确认属于昨天的作品，每轮再处理最多 10 条其他收藏。任务结束后，打开「全部收藏」查看结果。

> 「昨日收藏」按点收藏的日期归档。比如周一发布的视频，周五收藏，应当出现在周五。选择「逐条收藏分页时间」后，工作台会先追上新收藏，再从断点分批补历史日期。更改时间来源会清空已记录的收藏日期，下一次同步会按新设置重新核对。

## 数据与隐私

| 环节 | 数据去向 |
| --- | --- |
| 读取收藏 | 独立的浏览器会话使用你保存的 Cookie 访问抖音。工作台网页默认只监听本机 `127.0.0.1`。 |
| 分析内容 | 视频在本机提取语音和关键帧。配文、逐字稿、图文图片或视频关键帧会交给你配置的模型；使用 API 服务时，这些内容会发送给对应服务商。 |
| 核实仓库 | 工作台向 GitHub 查询公开仓库或搜索候选项目，结合仓库简介和 README 生成项目卡。GitHub Token 可选。 |
| 保存结果 | 默认数据库是 `.local/desk.db`，保存摘要、原作链接、仓库关系、打开状态和账号配置。Cookie、API Key 和 GitHub Token 以明文存于本机数据库，备份时请按凭据保管。 |
| 清理素材 | 原视频、图片、音频和逐字稿放在任务临时目录，单条处理结束即清理。重启时会回收上次中断的残余文件。 |

## 常见问题

**同步完成了，为什么「昨日收藏」是空的？**

先切到「全部收藏」。如果能看到作品，再看「时间待确认」，并按上面的步骤核对账号返回的时间字段。作品发布时间不能用来推算你哪一天点了收藏。

**为什么能看到作品链接，却还没有摘要？**

列表索引和模型分析分两步进行。先在设置里测试图片识别。遇到带语音的视频，再测试短音频。两项通过后重新同步，工作台会继续处理队列中的作品。

**项目名认出来了，为什么没有仓库卡？**

切换到「项目待确认」。只有名称时，可从候选中选定仓库。如果遇到 GitHub 匿名查询限额，可以等额度恢复，或在设置里填写自己的 Token，再点「重试 GitHub 查询」。

**关掉浏览器以后，还会自动同步吗？**

只要工作台进程仍在运行就可以。默认每天北京时间 07:00 同步，可在设置里修改。退出程序或关机后定时器会暂停，重新启动后也可点「立即同步」。

## 本地开发

应用使用 Flask、SQLite 和 Playwright。收藏分页在 `desk/source.py`，媒体处理与模型调用在 `desk/analysis.py`，GitHub 查询在 `desk/github.py`，同步和调度在 `desk/worker.py`。

```bash
# 使用临时数据库运行测试
.venv/bin/python -m unittest discover -s tests -v

# 以独立的数据目录和端口启动第二个工作台
FAVORITES_DATA="$HOME/.douyin-learning-demo" DESK_PORT=8733 .venv/bin/python app.py
```

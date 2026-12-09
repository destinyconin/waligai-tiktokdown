# TikTok Down

基于 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 封装的全平台视频与音频桌面客户端（Windows · Python + Edge WebView2），采用极简浅灰新拟态（Soft UI / Neumorphism）视觉风格，**下载安装包一键安装到桌面，双击直接使用，全程无需命令行**。

## 核心特性（v1.0.7）

- **独立「字幕编辑、声音克隆与音频分离工作台」**：
  - 顶部导航栏首位新增 **「字幕编辑」**，支持一键导入刚刚下载的视频、本机视频或 `.srt/.vtt` 字幕，内置本地流媒体预览播放器与 **四轨可视化时间线（视频轨 / 独立原音轨 / 字幕轨 / 克隆配音轨）**；
  - **独立轨道分离、喇叭静音与键盘 `Del` 快捷删除**：点击顶部 **「分离原音频」** 直接将视频原音分离到左下角 **「原音轨」**（无需导出到本地文件夹），选中原音轨按键盘 `Delete` 即可删除原声只留画面（支持一键「恢复原音」）；原音轨与配音轨均带独立 **喇叭静音按钮**（关闭即实时静音且不参与导出），字幕轨支持 **显示/隐藏开关**，选中任意字幕按 `Delete` 即可直接删除；
  - **自动检查语言 + 智能对齐 + 自动滚动跟随 + 逐句修错字**：支持本地 Whisper 自动检测人声语种与置信度，一键识别并自动对齐视频时间线，播放或点击任意字幕时右侧文本列表 **自动平滑滚动居中定位**，支持逐句修改文字、批量查找替换、拆分/合并与一键翻译；
  - **17 项专业字幕样式与特效（100% 所见即所得导出）**：完整分类支持 **字体（默认抖音美好体）、字号、样式（粗体/斜体/下划线）、颜色、字间距、行间距、对齐方式、缩放、等比缩放、位置（支持画面直接拖拽与居中吸附）、平面旋转、不透明度、描边、圆角背景、外发光、投影阴影、圆弧弯曲**，并内置 5 套一键风格预设与单句独立样式；
  - **原视频音频分离（FFmpeg + AI 人声/伴奏分离）**：除直接分离到时间线原音轨外，还在音频面板提供一键导出 MP3/WAV 及基于开源 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) UVR MDX-NET 本地离线分离 **纯人声** 与 **纯伴奏（BGM）**，换配音时可只保留伴奏；
  - **多模型高精度零样本声音克隆 & 语气语调增强 & 音画对齐合成**：上传 3~15 秒参考语音（保留完整原始动态与自然语调），支持自由切换 **ZipVoice 全量高保真版（FP32 · 16步）**、**ZipVoice Distill FP32**、**ZipVoice Distill INT8**、**Pocket TTS（高表现力英文）**，以及外部高表现力开源模型接口（**CosyVoice2/3 指令情感控制**、**GPT-SoVITS v2/v3**、**Fish-Speech / OpenAudio**）；内置 **推理步数 / CFG 引导强度**、**标点自然停顿分句** 与 **5 种语气情感风格（自动/活泼/沉稳/温柔/激情）**，支持输入任意文字或按字幕一键合成并对齐导出完整 MP4 视频。
- **全平台解析下载**：支持抖音（内置官方分享页无水印 1080P/720P 解析与 `v.douyin.com` 短链/口令识别）、YouTube（内置 `yt-dlp-ejs` + Node.js 求解支持 4K/2K/1080P）、B站、小红书、Instagram、TikTok 等 1000+ 站点。
- **Edge Cookies 自动同步中心**：复用微软官方 Edge WebView2 `CookieManager` 接口，一键打开内置 Edge 窗口登录/加载目标站点，自动抓取并持久化保存全域名 Cookies（含 `HttpOnly`），启动与每次解析前自动刷新生效。
- **yt-dlp 内核自动检查与热更新**：启动时自动检测 PyPI 最新版 `yt-dlp` 与 `yt-dlp-ejs`，支持在打包后的 `.exe` 中自动下载校验并热更新内核，一键重启即刻生效。
- **AI 语音识别生成字幕 + 多语种字幕翻译 + 硬字幕烧录**：
  - 优先下载平台自带官方/自动字幕；遇到抖音、小红书等**无自带字幕**的视频时，自动启动本地离线 AI 语音识别（`faster-whisper` / CTranslate2）从音轨生成精准时间轴字幕；
  - 支持将任意语种字幕翻译为 **简体中文 / 繁體中文 / English / 日本語 / 한국어 / Français / Deutsch / Español / Русский**，支持 **双语字幕（译文 + 原文）** 与 **仅译文** 模式；
  - **自定义字幕样式工作台（默认内置「抖音美好体」）**：支持自由选择字幕字体（内置字节跳动开源「抖音美好体」、微软雅黑、黑体、思源黑体、楷体、仿宋、Arial、Impact）、字号大小、画面位置（底部/中下/居中/顶部）、上下边距、主/副字幕颜色、描边颜色与粗细及半透明深色底框，提供所见即所得实时预览；
  - 内置「本地视频/字幕」工具，直接选取电脑里已有的 `.mp4`/`.mkv` 视频即可一键 AI 识别 + 翻译 + 烧录硬字幕，或直接翻译 `.srt`/`.vtt`。
- **FFmpeg 视频镜像翻转 & `aetilius/pHash` 感知哈希去重与校验**：
  - 下载视频时一键勾选 **「镜像」**，自动对下载的视频执行水平镜像翻转（`hflip`）；若同时启用硬字幕，系统会在镜像后再执行 AI 识别与烧录，确保字幕始终正向清晰；每次下载自动隔离处理并按 `_镜像` / `_改哈希` / `_镜像_改哈希` 独立命名，同一链接多次下载互不覆盖、不会二次翻转；
  - 参考开源项目 [aetilius/pHash](https://github.com/aetilius/pHash) 实现 **图像/视频 DCT 64 位感知哈希** 与 **音频 Bark 频带感知哈希**，勾选 **「改哈希」** 后自动通过 FFmpeg 组合变换并闭环校验，自动升档直至将视频 DCT 汉明距离（默认 `≥ 20/64`）与音频 BER（默认 `≥ 35%`）拉出相似阈值之外；
  - 内置独立 **「pHash 工具 / 校验」** 窗口，支持对本机任意图片 / 视频 / 音频计算原始感知哈希、执行镜像与改哈希、可视化查看前后哈希距离对比，并支持任意两个本地文件的感知哈希相似度比对。
- **极简双栏高效工作台**：动态画质与纯音频（FLAC / 320K MP3 / 128K MP3 / M4A）单选、原始流列表、播放列表勾选批量下载、多任务并发队列、下载历史归档与收藏夹管理。

## 下载与安装（普通用户）

1. 前往本仓库 [Releases](https://github.com/destinyconin/waligai-tiktokdown/releases) 下载最新版 `TikTokDown-Setup-v1.0.7.exe`。
2. 双击安装程序，点击「一键安装到桌面」（无需管理员权限）。
3. 双击桌面 **`TikTok Down`** 图标即可使用。

> 高清音视频合并、提取 FLAC/MP3、嵌入封面与字幕需要 [FFmpeg](https://ffmpeg.org/download.html)；YouTube 需本机已安装 Node.js 或 Deno。程序会自动检测系统环境，也可在「偏好设置」中手动指定路径。

## 从源码运行与打包

```powershell
pip install -r requirements.txt

# 直接运行
python main.py

# 打包 TikTokDown.exe 与 TikTokDown-Setup-v1.0.7.exe 并安装到桌面
python build_exe.py --install
```

## 目录结构

| 文件 | 说明 |
| --- | --- |
| `main.py` | 桌面窗口入口（优先加载热更新 `yt-dlp` + WebView2 + Win11 标题栏融合） |
| `videdown/engine.py` | 多线程解析引擎、并发下载队列、下载后自动字幕翻译与嵌入 |
| `videdown/douyin_patch.py` | 抖音分享页无水印 1080P/720P 解析与短链/口令规范化 |
| `videdown/edge_cookies.py` | Edge Cookies 自动同步、Netscape 合并与持久化 |
| `videdown/subtitles.py` | 本地 Whisper AI 语音识别、多语种批量翻译、字幕重定时与 DouyinSans 硬字幕烧录 |
| `videdown/phash_tool.py` | 基于 `aetilius/pHash` 的图像/视频 DCT + 音频 Bark 感知哈希计算、FFmpeg 镜像与闭环改哈希 |
| `videdown/media_server.py` | 仅绑定本机的 HTTP 206 Range 流媒体服务，支持编辑器内高清视频与音轨同步预览 |
| `videdown/voice_studio.py` | 基于 `sherpa-onnx` 的 ZipVoice 零样本声音克隆、音色库管理与 UVR AI 人声/伴奏分离 |
| `videdown/studio_export.py` | 视频/音频波形解析与 FFmpeg 高保真透明字幕图层 + 多音轨对齐合成导出引擎 |
| `videdown/updater.py` | `yt-dlp` / `yt-dlp-ejs` 自动检测与运行期纯 Python 轮子热更新 |
| `videdown/options.py` | 动态清晰度分组与 yt-dlp 参数构建 |
| `videdown/bridge.py` | Python ↔ WebView2 JS 通信桥 |
| `videdown/storage.py` | 设置、历史、收藏持久化与旧目录无缝迁移 |
| `videdown/web/` | 新拟态前端界面（`index.html` / `styles.css` / `app.js` / `editor.js`） |
| `installer_app.py` | 独立 Windows GUI 安装向导 |
| `build_exe.py` | PyInstaller 一键打包脚本 |

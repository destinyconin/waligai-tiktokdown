# TikTok Down

基于 [yt-dlp](https://github.com/yt-dlp/yt-dlp) 封装的全平台视频与音频桌面客户端（Windows · Python + Edge WebView2），采用极简浅灰新拟态（Soft UI / Neumorphism）视觉风格，**下载安装包一键安装到桌面，双击直接使用，全程无需命令行**。

## 核心特性（v1.3.0）

- **通用「数字人」创作工作台**（位于顶部导航栏首位，在「字幕编辑」之前）：
  - **五大顶流开源数字人全版本自由选择 + 自动弹窗一键部署**：
    - **蚂蚁 EchoMimic**：`V3 Flash`（最新 AAAI 2026 · 8 步极速 768P）、`V3`、`V2 半身数字人`、`V1 加速版`、`V1`；
    - **字节 LatentSync**：`1.6`（512×512 高清唇齿细节对口型）、`1.5`（8GB 显存友好）；
    - **快手可灵 LivePortrait**：`Human v1`（高速肖像表情迁移与边缘融合）、`Animals`（萌宠开口动画）；
    - **复旦 Hallo**：`Hallo 3`（CVPR 2025 Video-DiT 动态背景）、`Hallo 2`（长时长高分辨率）、`Hallo 1`；
    - **MeiGen InfiniteTalk**：`Single 480P`、`Single 720P`、`Multi 480P`（无限时长头身口型全联动）；
    - 内置 **快速音画预览（FFmpeg · 无显卡立即可用）** 与 **远程 GPU 推理服务 API**（无独显也可对接云端 4090/5090 节点）；选择任意未部署版本自动弹出与 Whisper/语音一致的一键自动部署弹窗（按 RTX 50/40 CUDA 12.8 或 CPU 自动配置隔离环境与断点续传下载）；
  - **多模式可视化预览 + 驱动音频试听甲板**：支持上传人物照片（JPG/PNG/WEBP）或实拍视频（MP4/MOV/MKV）及一键导入已下载视频，提供 **原始形象 / 生成成品 / 左右并排对比** 三种预览模式；下方集成 **驱动音频试听区**（真实波形、点击跳转试听、音量控制与 WAV 导出）；
  - **无缝直连「声音克隆 & 音频」与「音频分离 & BGM 混音」**：在数字人页面右侧直接接入共享音色库与全系列 23 个声音克隆模型（GPT-SoVITS V5~V2 / IndexTTS 2.5~1.0 / Qwen3-TTS / ZipVoice），生成克隆配音后自动绑定为数字人驱动音频；支持 UVR 本地分离纯人声/纯伴奏并在生成数字人成品时保留 BGM 混音；成品一键 **「送至字幕编辑」** 添加抖音美好体特效字幕。

- **独立「字幕编辑、声音克隆与音频分离工作台」**：
  - 顶部导航栏首位新增 **「字幕编辑」**，支持一键导入刚刚下载的视频、本机视频或 `.srt/.vtt` 字幕，内置本地流媒体预览播放器与 **四轨可视化时间线（视频轨 / 独立原音轨 / 字幕轨 / 克隆配音轨）**；
  - **独立轨道分离、喇叭静音与键盘 `Del` 快捷删除**：点击顶部 **「分离原音频」** 直接将视频原音分离到左下角 **「原音轨」**（无需导出到本地文件夹），选中原音轨按键盘 `Delete` 即可删除原声只留画面（支持一键「恢复原音」）；原音轨与配音轨均带独立 **喇叭静音按钮**（关闭即实时静音且不参与导出），字幕轨支持 **显示/隐藏开关**，选中任意字幕按 `Delete` 即可直接删除；
  - **自动检查语言 + 智能对齐 + 自动滚动跟随 + 逐句修错字**：支持本地 Whisper 自动检测人声语种与置信度，一键识别并自动对齐视频时间线，播放或点击任意字幕时右侧文本列表 **自动平滑滚动居中定位**，支持逐句修改文字、批量查找替换、拆分/合并与一键翻译；
  - **17 项专业字幕样式与特效（100% 所见即所得导出）**：完整分类支持 **字体（默认抖音美好体）、字号、样式（粗体/斜体/下划线）、颜色、字间距、行间距、对齐方式、缩放、等比缩放、位置（支持画面直接拖拽与居中吸附）、平面旋转、不透明度、描边、圆角背景、外发光、投影阴影、圆弧弯曲**，并内置 5 套一键风格预设与单句独立样式；
  - **原视频音频分离（FFmpeg + AI 人声/伴奏分离）**：除直接分离到时间线原音轨外，还在音频面板提供一键导出 MP3/WAV 及基于开源 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) UVR MDX-NET 本地离线分离 **纯人声** 与 **纯伴奏（BGM）**，换配音时可只保留伴奏；
  - **全系列开源声音克隆 & 一键零门槛自动部署（适配无显卡 CPU 与 RTX 40/50 系显卡）**：
    - 集成 **[bilibili/GPT-SoVITS](https://github.com/bilibili/GPT-SoVITS)**（`V5 Turbo` / `V5 Dev` / `V4` / `V3` / `V2 Pro Plus` / `V2 Pro` / `V2` 全版本）、**[index-tts/index-tts](https://github.com/index-tts/index-tts)**（`2.5` / `2.0` / `1.5` / `1.0` 全版本，支持情感解耦与时长控制）、**[QwenLM/Qwen3-TTS](https://github.com/QwenLM/Qwen3-TTS)**（`0.6B/1.7B Base` 3秒克隆、`0.6B/1.7B CustomVoice` 内置主播+情感指令、`1.7B VoiceDesign` 文字自由捏声线），以及内置 **ZipVoice（INT8 / FP32 / 原版全量）**、**Pocket TTS** 与外部 API 连接器；
    - **零门槛一键部署弹窗**：选择任意尚未部署的语音模型或 Whisper 模型（`tiny / base / small / medium / large-v3-turbo / large-v3`）时，自动弹出部署窗口，显示硬件适配方案与实时下载/环境配置进度条（自动引导便携式 `uv` 隔离环境，**无需用户电脑安装 Python、Git 或 Conda**，自动优选国内 HF-Mirror + 清华镜像源并支持断点续传），部署至 100% 自动选中并立即可用；
    - **自动硬件算力适配（无独显 CPU & NVIDIA RTX 40 / 50 系）**：自动通过 `nvidia-smi` 检测显卡架构与驱动版本——RTX 50 系（Blackwell `sm_120`）自动安装 PyTorch **CUDA 12.8 (`cu128`)** + `bfloat16`，Whisper 自动强制 `float16` 并配置 cuBLAS 12 / cuDNN 9 避开 Blackwell INT8 崩溃；RTX 40 系（Ada `sm_89`）按驱动版本自动匹配 `cu128/cu124`；无独显电脑自动安装轻量 PyTorch CPU 版与 `int8` 推理；偏好设置新增 **「AI 算力与模型」** 统一管理面板，支持一键切换设备策略、管理与卸载模型及释放显存/内存。
- **全平台解析下载与全视频格式输出（含手机主流拍摄格式）**：支持抖音（内置官方分享页无水印 1080P/720P 解析与 `v.douyin.com` 短链/口令识别）、YouTube（内置 `yt-dlp-ejs` + Node.js 求解支持 4K/2K/1080P，且内置纯音频 `.m4a` 误下拦截与无 FFmpeg 单流兜底）、B站、小红书、Instagram、TikTok 等 1000+ 站点；下载页与设置页支持 10 种输出格式（**MP4 H.264 手机通用 / MP4 HEVC 高效率 / MOV H.264 iPhone 兼容 / MOV HEVC iPhone 原生 / 3GP 手机轻量 / M4V Apple / MKV 无损 / WebM / AVI / 自动原封装**），自动无损跳过/转封装并在编码不兼容时智能转码（补齐 `yuv420p`、`hvc1`、`faststart`）。
- **运行环境检测与一键便携安装（FFmpeg / Deno / uv）**：在新电脑安装后若缺少 **FFmpeg（核心必需，约 88 MB）** 或 **Deno（YouTube 高清 JS 求解器，约 42 MB）**，启动时自动弹出「运行环境与工具一键安装」提示（底部状态栏也会常驻提醒，点击相关功能前自动引导）；支持断点续传与国内镜像/备用源容灾，便携安装至 `%APPDATA%\TikTokDown\tools\`，**无需管理员权限、无需配置环境变量、安装完无需重启立即生效**。
- **Cookies 统一管理中心 & 多浏览器智能自动切换**：将全部 Cookies 设置整合至顶部 **`Cookies`** 按钮弹窗，内置 **3 步图文引导**、**7 大平台一键登录（抖音 / YouTube / X (Twitter) / TikTok / B站 / 小红书 / Instagram，精准识别 `已登录 / 仅访客 / 未同步`）**、**任意其他网址输入同步** 与 **多浏览器（Chrome / Edge / Firefox / Brave / Vivaldi / Opera）读取合并**；默认开启 **「失败时自动切换其他浏览器」**，当 `x.com` / YouTube / 抖音某条链接遇到限流、锁库或失效时自动依次尝试其他可用来源及访客模式，不再需要手动在 Chrome 与 Edge 之间反复切换。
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
- **极简双栏高效工作台**：顶部主导航精简为 **`数字人 | 字幕编辑 | 解析下载`**，右侧面板直接整合 **任务队列 / 下载历史 / 收藏夹** 三标签（支持搜索筛选、实时计数、点击下载自动切回队列）；顶部 **`Cookies`** 胶囊实时联动当前生效来源（内置同步条数 / Chrome / Firefox / 自定义 `cookies.txt`）；支持动态画质与纯音频单选、原始流列表及播放列表批量下载。

## 下载与安装（普通用户）

1. 前往本仓库 [Releases](https://github.com/destinyconin/waligai-tiktokdown/releases) 下载最新版 `TikTokDown-Setup-v1.3.0.exe`。
2. 双击安装程序，点击「一键安装到桌面」（无需管理员权限）。
3. 双击桌面 **`TikTok Down`** 图标即可使用。

> 高清音视频合并、提取 FLAC/MP3、嵌入封面与字幕需要 [FFmpeg](https://ffmpeg.org/download.html)；YouTube 需本机已安装 Node.js 或 Deno。程序会自动检测系统环境，也可在「偏好设置」中手动指定路径。

## 从源码运行与打包

```powershell
pip install -r requirements.txt

# 直接运行
python main.py

# 打包 TikTokDown.exe 与 TikTokDown-Setup-v1.3.0.exe 并安装到桌面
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

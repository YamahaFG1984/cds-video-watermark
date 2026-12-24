# 教学视频批量水印工具

基于 Python（FastAPI + Pillow + SQLite）与本机 FFmpeg 的教学视频批量动态水印工具，支持 **macOS** 与 **Windows** 本机运行。

## 核心功能
- **灵活批量组合**：支持「1 视频 → 多学员」、「多视频 → 1 学员」及「多视频 → 多学员」。
- **三种视频导入方式**：拖拽/多选流式上传、本机单文件或整个课程文件夹路径免拷贝导入、历史视频多选复用。
- **动态防盗录水印**：支持「**全屏缓慢漂移**（默认，边缘平滑反弹）」与「每 10 秒切换位置」两种模式。
- **多编码策略可选**：默认推荐 `libx264`（教学录屏速度极快、体积更小、清晰度稳），同时自动探测本机实际可用的硬件编码器（Mac `VideoToolbox` / Windows `NVENC`、`QSV`、`AMF`）。
- **学员名单录入**：支持多行文本直接粘贴（兼容 Excel/表格 Tab、空格、中英文逗号、自动跳过表头与去重）及逐条表单录入。
- **实时任务管理**：提交前弹窗二次确认、提交后自动清空左侧表单、实时进度/倍速/耗时展示、取消与失败重试、一键打开输出目录，以及发片后「清空本次任务视频」释放硬盘空间。

## 输出目录归档规则
成品保存在 `data/outputs/<时间>_<任务名>/` 下：
- **单视频 × 多学员**：`任务目录/姓名_手机号.mp4`
- **多视频 × 单/多学员**：按学员自动分文件夹归档，避免发错人：
  `任务目录/姓名_手机号/原视频名_姓名_手机号.mp4`

## 本机部署与启动

### macOS
1. 确保已安装 Python 3.9+ 和 FFmpeg（`brew install ffmpeg`）。
2. 初始化虚拟环境并安装依赖：
   ```bash
   python3 -m venv .venv
   .venv/bin/pip install -r requirements.txt
   ```
3. 启动方式（二选一）：
   - 终端运行：`.venv/bin/python run.py`
   - Finder 双击：`start_mac.command`

### Windows
1. 安装 Python 3.9+（安装时勾选 **Add Python to PATH**）。
2. 准备 FFmpeg（任选一种）：
   - **推荐（免配环境变量）**：下载 Windows 便携版 FFmpeg，将 `ffmpeg.exe` 和 `ffprobe.exe` 放入项目根目录下的 `bin\` 文件夹。
   - 或通过 `winget install Gyan.FFmpeg` 安装到系统 PATH。
3. **双击启动**：直接双击 [start_win.bat](file:///Users/guiaixiao/cds-project/cds-video-watermark/start_win.bat) 即可启动服务并自动打开浏览器（首次运行会自动创建 `.venv` 并安装依赖；如果服务已在运行，再次双击会直接重新打开页面）。
4. **放桌面 / 开机自启（方便业务同事）**：
   - **放桌面**：右键 `start_win.bat` →「发送到」→「桌面快捷方式」，可改名为 `教学视频水印工具`，电脑重启后双击桌面图标即可使用。
   - **开机自启（可选）**：按 `Win + R` 输入 `shell:startup` 回车，把快捷方式拖进打开的「启动」文件夹，以后每次开机就会自动启动。

## 常用环境变量（可选）
- `WATERMARK_MAX_WORKERS`：并发转码数（默认按本机线程数自动设定：≥24 线程为 `6` 路、≥12 线程为 `4` 路、≥8 线程为 `3` 路、其余 `2` 路）
- `WATERMARK_MAX_NVENC_SESSIONS`：NVIDIA 显卡最大并发 NVENC 会话数（默认 `3`，超出并发自动分流给 CPU `libx264` 混跑；若新驱动支持可调至 `5`）
- `WATERMARK_PORT`：服务端口（默认 `8000`）
- `WATERMARK_DATA_DIR`：自定义数据与输出根目录（默认 `./data`）
- `WATERMARK_FONT`：自定义中文字体文件路径（也可直接将 `.ttf`/`.ttc` 放入 `fonts/` 目录）

## 本机性能压测脚本
在目标部署机器上可运行 30 秒片段对比测试，量化各编码器与并发混跑的真实吞吐：
```bash
# macOS
.venv/bin/python benchmark.py /path/to/video.mp4

# Windows
.venv\Scripts\python.exe benchmark.py "D:\path\to\video.mp4"
```

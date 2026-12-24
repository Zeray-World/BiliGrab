# BiliGrab · B 站视频下载工具

> **粘个链接，选好清晰度，点一下就行。**

![Python](https://img.shields.io/badge/Python-3.10%2B-3776ab?logo=python&logoColor=white)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-2563eb?logo=windows&logoColor=white)
![UI](https://img.shields.io/badge/UI-pywebview-4b8bbe)
![Downloader](https://img.shields.io/badge/downloader-yt--dl-ff6b6b)
![License](https://img.shields.io/badge/License-MIT-green)

一个基于 **Python + pywebview + yt-dlp** 的 B 站视频下载桌面工具：输入 BV / av 号、视频链接或关键词，就能下载视频、MP3 音频、弹幕和封面，支持多 P 批量与并发队列。

> 说明：界面布局参考了 JiJiDown 的风格，其余解析、下载、任务队列、界面交互与样式均为自行实现并优化。

---

## 界面截图

![首页 · 解析详情](screenshots/01-home-detail.png)

粘贴链接或 BV 号回车解析：封面、UP 主、播放数据、简介、分P列表一目了然；左侧勾选要下载的内容（视频 / MP3 / 弹幕 / 封面）和清晰度。

![关键词搜索](screenshots/02-search.png)

不记得 BV 号就直接搜关键词，点结果或「解析」即可进入详情页。

![下载管理 · 已完成](screenshots/03-downloads.png)

下载管理分「下载中 / 已完成」两个页签：进度、速度、剩余时间实时刷新，支持暂停、继续、取消、重试；完成后可一键打开文件或所在文件夹。

![设置](screenshots/04-settings.png)

下载目录、并发数、默认画质、MP3 码率、自定义背景图、扫码登录 / SESSDATA 都在这里。

---

## 功能

- **解析**：支持 BV 号、av 号、视频链接、b23.tv 短链；输入关键词则直接搜索
- **下载内容**
  - 视频：1080P / 720P / 480P / 360P 可选（登录后支持更高画质），yt-dlp 自动合并为 MP4
  - MP3 音频：320 / 192 / 128 kbps 可选
  - XML 弹幕、视频封面
- **多 P / 批量**：分P列表可全选 / 单选，一次创建多个任务
- **任务队列**：并发数可调（1–8），支持暂停、继续、取消、重试、全部开始 / 全部暂停 / 删除全部
- **下载管理**：下载中 / 已完成两个页签，已完成记录重启后保留
- **历史记录**：解析过的视频自动保存，首页可一键回看或删除
- **设置**：下载目录、并发数、默认画质、MP3 码率、完成后自动打开文件夹、自定义背景图
- **账号**：B 站 App 扫码登录，或手动填写 SESSDATA；Cookie 只存在本地 `config.json`

---

## 快速开始

1. 安装 [Python 3.10+](https://www.python.org/downloads/)（安装时勾选 *Add python.exe to PATH*），并确保 `ffmpeg` 在 PATH 中（用于合并视频 / 转码 MP3；也可以把 `ffmpeg.exe` 放到程序目录的 `bin/` 下）
2. 双击 `一键安装依赖.bat`（或手动执行 `pip install -r requirements.txt`）
3. 双击 `一键启动.bat`

首次启动会创建默认下载目录 `~/Downloads/BiliGrab`，可在「设置」里修改。

---

## 目录结构

```
main.py            入口与前后端桥接（pywebview 无边框窗口）
core/
  bili.py          B站公开接口：视频详情、搜索、弹幕、扫码登录
  downloader.py    yt-dlp 下载封装：视频 / MP3 / 弹幕 / 封面
  tasks.py         任务模型与并发调度（暂停 / 继续 / 取消 / 重试）
  config.py        便携配置、历史记录、已完成任务
web/               前端界面（HTML / CSS / JS）
screenshots/       README 截图
requirements.txt   依赖清单
一键启动.bat         启动脚本（缺依赖会自动安装）
一键安装依赖.bat      仅安装依赖
```

运行时数据（`config.json`、`history.json`、`done.json`、`cookies.txt`、自定义背景图）都保存在程序目录下，已写进 `.gitignore`，不会被提交；整个文件夹拷走即可迁移。

---

## 常见问题

**没登录能下 1080P 吗？**
可以，未登录最高 1080P；扫码登录（或填 SESSDATA）后可下载 1080P+ / 4K / 大会员画质。

**窗口能拖边缘缩放吗？**
无边框窗口请用右上角「□」最大化 / 还原，不支持拖边缘缩放。

**提示缺少 ffmpeg？**
装一个 ffmpeg 并加入 PATH，或把 `ffmpeg.exe` 放进程序目录的 `bin/` 文件夹后重启。

**下过的视频再点下载会怎样？**
会重新下载并覆盖同名文件，保证拿到的就是当前选择的清晰度。

**Cookie 存在哪？**
只存在本机程序目录的 `config.json`，用于 yt-dlp 获取高画质；不会上传到任何地方。

---

## 环境

- Windows 10 / 11 x64（依赖系统自带的 WebView2 运行时，Win11 与新版 Win10 默认已有）
- Python 3.10+（在 Python 3.12 上验证过）
- ffmpeg（需在 PATH 或程序目录 `bin/` 下）

---

## 说明

- 本项目仅供个人学习、离线观看与资料归档使用；下载的内容请尊重原 UP 主版权，不要用于商业用途或二次分发。
- 本项目为第三方工具，与哔哩哔哩官方无关；哔哩哔哩等名称归其所有者。
- 仓库里没有任何账号、Cookie 或密钥信息。

## 依赖与许可

本项目以 [MIT License](LICENSE) 开源。使用的第三方库：

- [yt-dlp](https://github.com/yt-dlp/yt-dlp)（Unlicense）
- [pywebview](https://pywebview.flowrl.com/)（BSD-3-Clause）
- [requests](https://requests.readthedocs.io/)（Apache-2.0）
- [qrcode](https://github.com/lincolnloop/python-qrcode)（BSD）
- [Pillow](https://python-pillow.org/)（MIT-CMU）

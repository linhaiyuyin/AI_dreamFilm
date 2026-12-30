# AI DreamFilm

用 Python 调度 AI 短片制作。**按镜头生产画面，锁画后按台词配音，交付时逐包核对画面。** 改一句词可以只重录那一句，移动台词起点也能复用原录音。

> 🎬 **最新成片展示**　[《赤星，机械冲突》 · 在哔哩哔哩观看 ↗](https://www.bilibili.com/video/BV1aX2zzAEd3/)

[快速验证](#快速验证) · [分镜与调度](docs/workflow.md) · [接入模型和工具](docs/adapters.md) · [查看大图](docs/architecture.svg) · [MIT](LICENSE)

![短片生产关系图。三种镜头来源汇入静音锁画。角色台词在锁画后生成和对齐，经独立混音后与原视频流封装并复核。](docs/architecture.svg)

## 快速验证

用 [Python](https://www.python.org/downloads/) 3.10 或更高版本，在仓库根目录执行。第一组命令只用标准库，不需要 GPU、账号、模型或网络。请使用仓库**外**的新目录。

```sh
python -m dreamfilm demo ../dreamfilm-lab
python -m dreamfilm plan ../dreamfilm-lab
python -m dreamfilm verify ../dreamfilm-lab --mode demo
```

第一次生成一张含两镜、两句、一个跨镜头对白的计划和 13 份模拟回执。复核应显示 `0 built, 13 verified`。`demo` 不生成媒体。

安装含 `libx264` 和 `aac` 的 [FFmpeg](https://ffmpeg.org/download.html) 后，运行真实声画测试。可用 `--ffmpeg` 指定可执行文件的绝对路径。

```sh
python -m dreamfilm smoke ../dreamfilm-lab
python -m dreamfilm verify ../dreamfilm-lab --mode smoke
```

在 `../dreamfilm-lab/.dreamfilm/smoke/` 下查看 `mux/result.mp4` 和 `review/result.json`。测试图形与提示音由本机生成。预期为 **3 秒、72 帧、每声道 144,000 个采样**，且 `packet_hashes_match` 为 `true`。

## 开源范围

| 层次 | 交付内容 |
| --- | --- |
| 调度核心 | 分镜与连续性校验、依赖排序、按需执行、内容缓存、失败续跑、完整性复核 |
| 声画后期 | 通过 FFmpeg 逐镜统一规格、静音锁画、补齐句尾、分轨混音、复制视频流封装、解码验收 |
| 可选适配器 | 本机 ComfyUI 图、Blender、VoxCPM2、Qwen3-TTS Base、Qwen3-ASR、ForcedAligner、CAM++ |
| 自行提供 | 运行环境、第三方程序与权重、节点图、授权素材、角色声线，以及自选的口型、增强和同步检查实现 |

## 开始自己的项目

```sh
python -m dreamfilm init ../my-film
python -m dreamfilm plan ../my-film
```

编辑生成的 `project.json`，把素材放在同级 `inputs/`。已有 MP4 和 WAV 可直接走[文件交接示例](docs/workflow.md#从已有镜头和录音开始)。需要调用模型时，在仓库外按[适配器协议](docs/adapters.md)准备可信的 `tools.json`。

```sh
python -m dreamfilm doctor ../my-film --tools ../tools.json
python -m dreamfilm run ../my-film --tools ../tools.json --to lock
python -m dreamfilm run ../my-film --tools ../tools.json
python -m dreamfilm verify ../my-film --tools ../tools.json
```

正式结果在 `../my-film/.dreamfilm/live/`。只有完整运行和复核都成功，才将 `mux/result.mp4` 送审。技术检查通过后，仍需人工核对空间连续性、表演、音色和口型。

## 维护

用 `python -m unittest discover -s tests` 运行测试。未找到 FFmpeg 时跳过媒体测试，也可设置 `DREAMFILM_FFMPEG`。提交前运行 `python tools/check_release.py`，再按[发布清单](docs/workflow.md#发布清单)人工复核。

本仓库的原创代码与文档采用 [MIT](LICENSE)。第三方软件、模型和素材由使用者自行取得并遵守各自条款。仓库不附带制作工程、个人资料、账户配置、权重或成片。

# 工具与模型接入

[返回首页](../README.md) · [项目和时间线](workflow.md) · [调度图](architecture.svg)

控制端只用 Python 标准库。把每个供应方安装在自己的环境里，先在该环境单独跑通，再把可执行文件路径交给调度器。无需把多个深度学习框架装进同一个解释器。

## 接入顺序

1. 用 `demo` 检查调度，用 `smoke` 检查 [FFmpeg](https://ffmpeg.org/download.html)。参考构建为 FFmpeg 9.0.2，需提供 `libx264`、`aac`、`framehash`、`lavfi` 和 `-/filter_complex`。
2. 按需取得下表中的上游程序、权重和依赖。仓库不自动安装或下载。先用服务自己的例子验证硬件、版本、授权和文件读写。
3. 仅在仓库外保存本机工具表。每个实际使用的外部阶段都要有对应项。用 `doctor` 核对路径与提供方，再用 `run --to 节点名` 验证最短路径。`doctor` 不启动模型、不访问服务，也不判断显存是否足够。

| 用途 | 读者安装和准备 | 仓库提供 |
| --- | --- | --- |
| 图与视频 | [ComfyUI](https://github.com/Comfy-Org/ComfyUI)、自己的 API 图，可选 [Wan 2.2](https://github.com/Wan-Video/Wan2.2) 与 [LightX2V](https://github.com/ModelTC/LightX2V) | [comfy.py](../adapters/comfy.py) 向本机服务提交作业并取回一个结果 |
| 三维 | [Blender](https://www.blender.org/download/)、带活动相机和动画的可信场景、FFmpeg | [blender.py](../adapters/blender.py) 后台逐帧渲染并编码 |
| 普通话 | [VoxCPM2](https://github.com/OpenBMB/VoxCPM) 或 [Qwen3-TTS Base](https://github.com/QwenLM/Qwen3-TTS)、CUDA、兼容的 PyTorch、NumPy、SoundFile | [voice.py](../adapters/voice.py) 整句合成，不读取视频 |
| 回听与测量 | [Qwen3-ASR 与 ForcedAligner](https://github.com/QwenLM/Qwen3-ASR)、可选 [CAM++ ONNX](https://github.com/FunAudioLLM/CosyVoice)、torchaudio、ONNX Runtime | [speech.py](../adapters/speech.py) 测错字、字词时间和可选的声线相似度 |
| 其他工序 | 可选 [MOSS-TTS](https://github.com/OpenMOSS/MOSS-TTS)、[RIFE](https://github.com/hzwer/ECCV2022-RIFE)、[Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN)、[SyncNet](https://github.com/joonson/syncnet_python) 等 | 自备服务、图或遵循下述协议的程序。未打包这些工具的推理实现 |

## 工具表

下面是示例 `tools.json`。`/opt/df` 是占位目录，路径必须替换为本机绝对路径，Windows JSON 可用正斜杠。只保留已安装的条目。`revision` 写自己的运行环境和模型修订标识，不能照抄示例值长期不变。

```json
{
  "version": 1,
  "tools": {
    "blender": {
      "argv": ["/opt/df/blender", "--background", "--factory-startup", "--disable-autoexec",
               "--python-exit-code", "1", "--python", "/opt/df/repo/adapters/blender.py",
               "--", "/opt/df/ffmpeg"],
      "revision": "scene-v1"
    },
    "wan": {
      "argv": ["/opt/df/python", "/opt/df/repo/adapters/comfy.py",
               "--graph", "/opt/df/local/video-api.json", "--map", "/opt/df/local/video-map.json",
               "--input-dir", "/opt/df/comfy/input", "--output-dir", "/opt/df/comfy/output"],
      "revision": "i2v-v1"
    },
    "voice.voxcpm2": {
      "argv": ["/opt/df/dub/python", "/opt/df/repo/adapters/voice.py",
               "--model", "/opt/df/models/VoxCPM2"],
      "revision": "voice-a-v1"
    },
    "voice.qwen": {
      "argv": ["/opt/df/dub/python", "/opt/df/repo/adapters/voice.py",
               "--model", "/opt/df/models/Qwen3-TTS-12Hz-1.7B-Base"],
      "revision": "voice-b-v1"
    },
    "speech": {
      "argv": ["/opt/df/dub/python", "/opt/df/repo/adapters/speech.py",
               "--model", "/opt/df/models/Qwen3-ASR-0.6B", "--max-cer", "0"],
      "revision": "listen-v1"
    }
  }
}
```

程序路径、参数中已有的绝对文件以及可选的 `watch` 文件列表参与指纹。工具表允许 `env` 列出额外传入的环境变量**名称**。请勿把密码、令牌或凭据值写进参数、工程或版本号。子进程默认只获取路径、系统、临时目录、语言等基础环境。更改权重目录、依赖、服务或环境变量后手动更新 `revision`。

## 镜头适配器

### ComfyUI

1. 在本机启动可信的 ComfyUI，默认监听 `127.0.0.1:8188`。另一个端口用 `--port` 指定。工作图由读者在 ComfyUI 内验证后导出为 **API 格式**。服务与调度器必须能访问同一组输入、输出目录。
2. 图生视频可用 `"source": "wan", "assets": {"reference": "still.png"}` 提供首帧。没有 `reference` 时，调度器先调用 `reference` 阶段。可为它配置独立的文生图程序或另一张 ComfyUI 图。ImageGen 成果可直接以本地 PNG 交接。
3. 在仓库外建一个映射文件。下例的节点号和字段仅作示意。`bind` 将调度参数或输入文件映射到已有的**标量**控件，不能覆盖节点间连线。`result` 指定保存节点以及它在 `/history` 中的结果字段。

```json
{
  "bind": {
    "file.image": ["11", "image"],
    "brief": ["22", "text"],
    "seed": ["33", "seed"]
  },
  "result": ["44", "images"]
}
```

- 上例要求该镜头写入 `brief` 和 `seed`。可按需绑定 `width`、`height`、`fps`、`frames`。时间线帧数与模型的采样帧数可能不同，按模型规则在本机图里换算。不要盲目把 24 fps 剪辑帧数直接交给 16 fps 生成器。
- 每个阶段必须保存一个文件。`reference` 为 PNG，`wan`、`enhance`、`face` 为 MP4。`wan` 必须绑定 `file.image`，增强绑定 `file.video`，面部表演还要绑定 `file.guide`。`"face": {"guide":"guide.wav","actor":"a"}` 所指的临时节奏不参与最终混音。
- 本机 ComfyUI 0.3.76 的基础节点测试中，`SaveVideo` 的 `format` 和 `codec` 设为 `auto`，结果从 `images` 取回。不同扩展的返回字段可能不同，以本机历史记录为准。
- 作业通过本机 `/prompt` 提交并查询 `/history/{id}`。`--wait` 默认 1,800 秒，外层 `--timeout` 应更长。超时后先查看服务队列，服务端作业可能仍在执行。服务自己的输出和历史由读者清理。回环地址不会阻止第三方节点自行联网。

### Blender

镜头使用 `"source":"blender", "assets":{"scene":"shot.blend"}`。适配器从场景起始帧开始，覆盖帧数、分辨率与帧率，关闭序列编辑器和合成器，输出临时 PNG 序列再编码。请在场景本身设好相机、渲染引擎、采样和材质。外链资源应由读者自行打包进私有场景，或用 `watch` 跟踪变化。依赖脚本驱动、VSE 或合成器的场景请在受信环境自行渲染后用 `file` 导入。

## 声音适配器

- `voices.a.engine` 填 `voxcpm2` 时选择 VoxCPM2。可传入有授权的 `reference` 与整数 `seed`，每句的 `direction` 用作表演提示。未提供参考音时不保证跨句音色一致。
- `qwen` 使用 Qwen3-TTS Base，`reference` 必填。默认只用说话人向量，降低参考台词尾音进入新录音的风险。只有明确添加 `--icl` 才使用参考文本，此时需提供与参考音逐字吻合的 `transcript`。这个适配器不把表演提示拼进台词。
- `recording` 指向已有 WAV 时直接导入该句，覆盖角色的默认引擎。需要接入新引擎，可把角色的 `engine` 设为 `moss` 并配置 `voice.moss`。音色设计与授权在仓库外完成。
- 启用 `checks.speech` 后，每句先按时间窗整理，再由 ASR **不提示原文**地回听。回听和台词经 Unicode 归一化、忽略大小写及标点后计算字符编辑距离。默认 `--max-cer 0`，与台词不同就停止。数字读法、语气词或方言可能需要人工复核。
- 可对 `speech` 增加 `--aligner /opt/df/models/Qwen3-ForcedAligner` 测量字词的全片采样区间。它不会移动录音。需要改变句内节奏时接入自己的 `align`。
- 可对 `speech` 增加 `--cam /opt/df/models/campplus.onnx`，此时每位说话人都要有授权参考音。要求兼容 80 维滤波器组输入。默认只在本机报告夹角余弦，不保存向量。只有传 `--min-similarity` 才按阈值拦截。短句、笑声与喊声应人工听辨，不存在通用合格分数。

## 自定义进程协议 v1

`runner` 用参数数组启动受信程序，在 `argv` 末尾追加一项 **UTF-8 请求文件的绝对路径**。工作目录是该节点的私有临时目录。输入只读，输出写到请求的 `output`。命令成功返回 0，超时、非零退出、空文件、链接输出或不合格报告都会中止当前运行。

```json
{
  "version": 1,
  "key": "c01.take",
  "stage": "voice.moss",
  "params": {"text":"准备好了吗？","role":"a","direction":"","seed":0,"transcript":""},
  "inputs": {"reference":"/opt/df/film/inputs/reference.wav"},
  "output": "/opt/df/film/work/result.wav"
}
```

| 阶段 | `inputs` 和关键参数 | 唯一输出 |
| --- | --- | --- |
| `reference` | 镜头 `assets` 和描述、种子、时间规格 | PNG |
| `wan` / `blender` | `image` / `scene`，帧数、宽高、帧率 | MP4 |
| `enhance` / `face` | `video`，表演另有 `guide` 和可选 `actor` | MP4 |
| `voice.<engine>` | 可选 `reference`，角色、文本、表演提示、种子 | 整句 WAV |
| `align` | `take`，`text`、`start`、`end`、`marks`、`fps`、`rate` | 精确填满该句时间窗的 WAV |
| `speech` | `audio`、可选 `reference`、原句和时间窗 | JSON，必须包含布尔值 `"pass": true` |
| `mix` | `line_<id>`、`bed_<name>`，`slots`、`beds` 和总时长 | 全片 WAV |
| `sync` | `master`、`slots` 和时间规格 | JSON，必须包含布尔值 `"pass": true` |

`align` 和 `mix` 输出必须为 48 kHz、双声道、PCM16 WAV，长度严格匹配。`conform`、`lock`、`mux` 和 `review` 保留给内置流程。工具不应就地修改输入，调用前请审查配置、模型代码、场景和节点。进程以当前用户权限运行，不提供沙箱。输出日志默认不转发以避免泄露私有内容，调试时可先在工具自己的本机环境里单独验证。

## 验证范围

控制端在 Windows 上使用 Python 3.10、3.12 和 3.14 运行过同一套测试。适配器集成检查使用独立环境中的 Blender 5.2.6、ComfyUI 0.3.76、VoxCPM 2.0.3、qwen-tts 0.1.1、qwen-asr 0.0.6 和 ONNX Runtime 1.23.2。版本记录用于说明测试条件，各环境按上游兼容矩阵单独配置。

ComfyUI 检查使用基础图形节点，验证提交、绑定、文件交接和编码。重型视频模型推理、具体面部工作图、MOSS-TTS 和 SyncNet 需要读者另行安装并验证。仓库不会把未接入的模型阶段自动替换成测试信号。

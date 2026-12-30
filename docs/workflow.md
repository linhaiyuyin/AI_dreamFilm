# 从镜头到交付

[返回首页](../README.md) · [放大调度图](architecture.svg) · [工具接入](adapters.md)

## 谁调用谁

制作时，Cinematic Video Workflow 负责分镜规划与审片规则，Harness 负责把镜号、台词、交接和验收串起来。这里把可公开的调度逻辑整理成独立 Python 实现。启动不依赖私人技能目录、聊天记录或制片数据库。

`python -m dreamfilm` 先用 [project.py](../dreamfilm/project.py) 验证项目，再由 [graph.py](../dreamfilm/graph.py) 构建有向无环图。[runner.py](../dreamfilm/runner.py) 按拓扑顺序逐个执行节点，调用 [media.py](../dreamfilm/media.py) 或本机适配器。分支表达数据依赖，当前调度器串行执行，便于共用一张显卡。

`plan --json` 给出可机读的接线表。`deps` 把上游结果作为文件传下去，`assets` 列出外部输入的字段名，`after` 只要求前一步成功。配音等待 `lock`，但不会拿到视频文件。每个启用的语音检查都必须通过，混音才会开始。

| 调度点 | 调用与交接 | 公开版边界 |
| --- | --- | --- |
| 筹备 | 导演或 GPT-6.3 Astra / Codex 把分镜、空间状态、角色表和台词写入 `project.json` | 接受结构化输入，不连接任何账号 |
| `s01.ref → s01.raw` | ImageGen 或其他来源的 PNG → ComfyUI 图 → Wan 2.2 I2V A14B。LightX2V 加速权重、文本编码器和 VAE 在图内配置 | 可用本机图适配器。私有节点图和模型不随附 |
| `s02.raw` | Blender Python 载入可信场景，按项目帧率渲染。Cycles、灯光、PBR 材质与动作由场景决定 | 附后台渲染适配器。也可用 `file` 导入现成视频 |
| `*.enhance → *.face` | 逐镜用 RIFE 补帧、Real-ESRGAN 放大、OpenCV 调色。对白镜头可用 MediaPipe 跟踪，HuBERT 提取临时节奏，TBDub 或三维下颌控制完成表演 | 两个可选接口可分别启用。需自配工作图或程序。禁止跨切点插帧 |
| `*.cut → lock` | 每镜统一分辨率、帧率、时长，移除音轨，再按分镜顺序拼接 | FFmpeg 生成静音锁画。剪辑师可先用 Blender VSE 做预剪，再按镜头导入 |
| `*.take` | 台词与角色表选择一个声音引擎。可用 VoxCPM2、Qwen3-TTS Base、自接 MOSS-TTS，或直接提供 WAV | 前两者附适配器。角色设计、声线授权与录音由读者管理 |
| `*.fit → *.speech` | 整句干声接收时间窗。Qwen3-ASR 独立回听，ForcedAligner 可量出字词位置，CAM++ 可比较参考音 | 默认仅补尾。可替换精调程序。语音检查按需开启 |
| `mix` | 合格对白按采样落位，叠加来自 Sound 或其他来源的环境、拟音和配乐分轨 | 参考实现用 FFmpeg 混成立体声。可换成 SciPy 或工作站混音程序 |
| `mux → review` | 锁画视频流和混音封装成 MP4。可先用 SyncNet 对成片做同步检查。再核对视频包、整片解码、时间戳与采样长度 | 内置 H.264 + AAC 参考交付。PyAV、ProRes、VSE 精编和人工审片属于外部制作环节 |

## 从已有镜头和录音开始

只需 Python、FFmpeg 和自己有权使用的两个文件。运行 `python -m dreamfilm init ../my-film`，将一段至少 3 秒的视频和一段不超过 2 秒的录音放入 `../my-film/inputs/`。用以下内容替换 `../my-film/project.json`。

```json
{
  "version": 1,
  "fps": 24,
  "size": [1280, 720],
  "shots": [
    {"id": "s01", "source": "file", "frames": 72, "assets": {"clip": "clip.mp4"}}
  ],
  "voices": {"a": {"engine": "recorded"}},
  "cues": [
    {"id": "c01", "role": "a", "start": 12, "end": 60,
     "text": "准备好了吗？", "recording": "line.wav"}
  ]
}
```

```sh
python -m dreamfilm doctor ../my-film
python -m dreamfilm run ../my-film --to lock
python -m dreamfilm run ../my-film
python -m dreamfilm verify ../my-film
```

先检查 `.dreamfilm/live/lock/result.mp4` 是否只有画面。原视频的声音不会进入交付。正式对白从第 12 帧开始，最多持续 48 帧。没有对白时可设置 `"voices": {}` 和 `"cues": []`，没有底声时混音轨为静音。

## 项目约定

| 项目 | 字段与行为 |
| --- | --- |
| 时间基准 | 镜头按数组顺序剪接。全片从第 0 帧开始，时间窗为左闭右开 `[start, end)`。`fps` 为 1 至 120 的整数且整除 48,000。24 fps 下每帧恰好 2,000 个采样。23.976 / 29.97 等分数帧率需先在外部套底。 |
| 镜头 | `size` 为偶数宽高。`shots[]` 必填 `id`、`source` 和正整数 `frames`。`source` 三选一，详见[适配器文档](adapters.md)。可选 `brief`、`seed`、`assets`、`enhance`、`face`。超长素材取开头的指定帧数，太短会失败。内置帧率转换不做光流预测。 |
| 空间连续性 | 前镜的 `out` 和后镜的 `in` 都是键值表。相同键必须同值，例如 `{"direction":"right"}`。只比较显式写出的相邻状态，无法从画面自动识别穿帮。 |
| 角色与对白 | `voices` 用角色标识映射 `engine`，可加 `reference`、`transcript`、`seed`。`cues[]` 必填 `id`、`role`、`text`、`start`、`end`。可加 `direction`、`marks`、`recording`。同一角色按时间排列且不得重叠，不同角色可以抢话。台词允许跨镜头。录音优先于合成。 |
| 口型 | `marks` 是句内严格递增的全片绝对帧号，描述看得见的开口、闭唇等节拍。精调程序可读取这些标记。内置 `align` 只做重采样、声道转换与补尾，超时应重录或配置精调程序。临时参考节奏只去 `face`。 |
| 独立声场 | `beds` 可写成 `{"room":"room.wav","foley":"steps.wav"}`。各轨从第 0 帧起，自动截到片尾或补静音。原型混音使用加和及限幅。正式响度、空间感与齿音须另审。 |
| 标识与文件 | 镜号和句号全局唯一。标识使用小写 ASCII 字母开头，可含数字和下划线，最多 40 字符。所有素材相对 `inputs/`，用 `/` 分隔。拒绝绝对路径、父目录、符号链接和目录联接。命令不许写进项目。 |
| 质检开关 | `"checks": {"speech": true, "sync": true}` 开启对应程序，缺少所需适配器或报告未通过就停止。两项默认关闭。每次改画面或台词都要复审声音和表演。 |

## 增量重跑

运行 `python -m dreamfilm plan ../my-film --json` 查看节点。`--to` 可选任意节点，例如 `s01.cut`、`lock`、`c01.fit`，只执行目标和其前置节点。

| 修改内容 | 重新执行的起点 | 可复用 |
| --- | --- | --- |
| 一句台词或表演方向 | 该句 `take` | 全部镜头、锁画、其他录音 |
| 只挪一句的起点 | 该句 `fit` 和混音时间表 | 原始干声、全部镜头 |
| 改单镜种子 | 对应图或渲染节点 | 其他独立镜头、对白录音 |
| 更换底声 | `mix` | 镜头、配音与逐句检查 |
| 调整语音检查阈值 | `speech` | 检查通过后，未改变的混音输入仍可复用 |

每个节点有独立目录。指纹由核心源码、模式、节点参数、输入文件内容、提供方命令和版本构成。下游按所消费的内容失效，上游重算结果相同可继续复用。模型目录、服务状态、插件和环境变量的值不会自动遍历。换权重、依赖或服务版本后要更新 `revision`，额外的小文件放进 `watch`。

模拟、信号测试和正式制作分别使用 `.dreamfilm/demo/`、`smoke/`、`live/`。同一模式只允许一个写入者。单步先写临时目录，成功后分别原子替换结果与回执。失败后修复原因，重跑相同命令即可。旧文件可能保留，**不要仅凭 MP4 存在判断成功**。`verify` 对当前计划重新计算指纹并逐文件复核，不会重新调用模型或替代人工复审。它依赖可信的本机回执。

## 验收与复现范围

- `review` 会检查固定帧率、分辨率、包时间戳、逐包 SHA-256、全片解码帧数、48 kHz 双声道采样数与音频连续性。AAC 解码末尾允许少于 1,024 个补齐采样。视频比较以静音锁画为基准，成片容器本身的哈希会随音频改变。
- 先静音看动作方向、镜头间位置和景别，再闭眼听台词是否自然，最后对照看唇齿、抢话与切点。自动检查无法保证戏剧效果、身份一致性或唇形准确。
- 可复现的是执行图、缓存规则、测试信号的时长与技术约束。编解码器版本、模型修订、硬件和随机实现可能改变实际输出字节。请在自己的私有记录中固定版本与输入摘要。

## 发布清单

1. 单独维护公开检出目录。原始项目、工具配置、模型、日志、缓存和所有媒体存放在目录外。`.gitignore` 默认忽略清单外路径。
2. 运行 `python -m unittest discover -s tests`。完整检查时确认 FFmpeg 可用，媒体测试没有跳过。
3. 按文件名逐项暂存。运行 `git diff --cached --check`、`python tools/check_release.py` 和 `git diff --cached`。增加公共文件时同步更新忽略规则与 [允许清单](../tools/check_release.py)。
4. 人工检查文本、链接、提交署名、历史和图形源文件。自动扫描只覆盖当前暂存快照及常见特征，不能识别所有隐私。
5. 用全新检出目录复跑首页命令，再发布审过的提交。第三方模型和素材不随 MIT 许可一并分发。

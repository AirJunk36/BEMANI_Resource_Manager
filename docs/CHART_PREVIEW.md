# Chart controls

Select **Full song preview** in a song package, choose a chart and enable **Chart preview**. For a BMS folder, select **Preview** on a chart in **Convert BMS**. Click the speed readout above the lanes to open the controls.

| Control | Effect |
|---|---|
| 1P / 2P / DP | Move the scratch side in single play. In double play, show either deck or both. |
| Lane order | Select two keys to swap them, or mirror, shuffle or reset a deck. Scratch, FX and laser tracks stay fixed. |
| NHS / FHS / CLASSIC | Pick one of 20 levels, set a green number or choose a fixed multiplier. Entering a green number switches to FHS at the current BPM. |
| SUDDEN+ / HIDDEN+ / LIFT | Cover the top or bottom, or raise the judgment line. Values are in thousandths of the lane height and must total less than 1,000. |
| IIDX Game UI | Use the selected song’s local play screen, switch to another installed version in that folder, or turn it off for plain lanes. |
| SDVX | Set LANE SPEED from 1.00 to 10.00 or HI-SPEED from 0.50× to 8.00×. |

FHS holds its multiplier through BPM changes. **Re-lock** restores the target green number at the current BPM. SDVX uses the representative BPM in the VOX file when present, otherwise the longest sustained BPM. Stops, constant scroll and manual speed events affect the lanes independently of audio.

Audio defaults to **1.0×**. The player offers 0.5×, 0.75×, 1.0×, 1.25× and 2.0×. The chart, BGA and Layer follow playback.

### Export a chart video

Open **Export chart preview** from the preview controls. Choose 480p, 720p or 1080p at 60 or 120 fps and save to a separate folder. The MP4 starts at the beginning, with the selected difficulty, playback speed, visuals and audio. Playback controls stay out of the video.

- SDVX uses portrait video and includes enabled HUD elements, background, effects, intro and ending.
- IIDX fits BGA and Layer inside the selected frame. With Game UI off or unavailable, they appear beside the chart. BMS includes the keysounds.

### IIDX version selection

The preview reads the installation containing the song. In a split installation, slot `0` holds an even release and slot `1` holds an odd release. The local music database identifies the release in each slot. For example, the other slot in an IIDX 33 folder may contain 32 or 34. An unidentified slot keeps its folder label. UI assets stay on your computer.

Score, combo and gauge simulate perfect hits, including the ends of charge notes.

Customize GREAT, lane cover and turntable. Animated covers use a still frame. The graph shows your simulated EX score, personal best (enter an EX score) and target. Choose a grade or enter a score. Newer themes also support DJ %, personal best and manual comparison scores. Choosing personal best hides the third bar. In SP, move the graph between the lanes and the video or to the outside edge. DP shows four video windows, or two with the graph on either side.

### Song details

Open **Song details** below **Full song preview** in the package list. Choose an IIDX or SDVX difficulty, then zoom or jump to a range of measures. Read each column from bottom to top, moving left to right. **PNG** saves the full chart at its original resolution, regardless of zoom or page. The chart is drawn from local files.

### SDVX preview

Open a full song and turn on **Chart preview**. The right panel controls the portrait view. It reads local, versioned resources and selects the newest available interface. Older installations can have only a lane or lack some animations. The viewer does not distribute playfield assets.

- Adjust track movement, visual effects, audio effects, background, Live2D and NEMSYS separately. The automatic laser warning uses the animation's loop and exit labels. Its lead time is adjustable. On supported charts, **Immersive Live2D** lets a scene hide the information panels. Leave it off to keep the panels visible.
- For MIXxION, enable chart effects and use the matching background. The first break adds static. The last break hides the upper lane through the result animation.
- The chart controls the lane's pitch, distance and tilt. During a full spin the lanes turn separately from NEMSYS, and the judgment line stays attached to NEMSYS. Holds and lasers can extend below the line. Turn off **Judgment line** to hide it without changing hit timing.
- Held lasers cycle between contact and idle textures every 50 ms, preserve the cabinet atlas colors, and keep a continuous texture position through curves. A miss uses a separate texture. Preview and export use the same phase.
- Choose a fixed judgment or a random preset. Custom weights are normalized across enabled outcomes. **Reroll** generates another run. Seeking and changing score panels keep the same judgments.
- The default panel shows the normal score, EX score and the EX gap from the maximum so far. Choose EX alone or hide the panel. The timeline preserves chip times and uses the local EX maximum, when available, to adjust the number of continuous ticks. These are simulated results. Hold and laser ticks, gauge recovery and some visual timings are estimates.
- Choose the judgment position from OFF, LOWER, NORMAL, UPPER and UPPER+. EARLY/LATE and the millisecond offset have separate visibility settings. The simulated offset stays within the selected judgment window. BPM warnings indicate the direction of the next change.
- Chart effects follow judgments. Missed holds and lasers drop their effects until the next successful tick. Turning off judgment text leaves scoring and audio active.
- **ARS** switches an empty EXCESSIVE gauge to EFFECTIVE, or MAXXIVE through EXCESSIVE to EFFECTIVE. Without ARS, the selected gauge never switches. Turn off automatic gauge control to set a value manually. Special gauges follow the selected interface. VARIATIVE offers ranks I through V.
- On versions 6 and 7, the gauge shows two decimal places below 10%, one from 10% to 99.9%, and no decimals at 100%.
- **INFINITY TRACK** adds a configurable timer, challenge and retry settings. Choose or randomize the avatar, ID and rank. Search local player titles by name or ID, pick one at random, or hide the title. VF is editable.
- On version 7, choose an ENJOY card with a navigator or a GACHI card with six editable radar values. Enter 0–250.00 or use **Copy chart radar**. The circle marks 100. Press Return or leave the field to apply changes.
- Measure lines scroll during the intro. The background and chart continue moving through the ending. Normal clears and failures pause briefly before TRACK COMPLETE or TRACK CRASH. UC, PUC and S-PUC lead into TRACK COMPLETE after a short gap when available. The default voice fills in for a missing navigator clip. Pause, skip or disable either sequence. Looping waits for the ending. Version 5 uses its standard score panel for EX and its PUC animation for S-PUC.

## 简体中文

打开乐曲包的**完整乐曲预览**，选择谱面，勾选**谱面预览**。BMS 在**转换 BMS** 的谱面行点**预览**。点击轨道右上角的流速数值可打开设置。

| 控件 | 用法 |
|---|---|
| 1P / 2P / DP | 单打切换盘轨左右位置。双打可看左盘、右盘或双盘。 |
| 轨道顺序 | 点两个键交换位置，也可镜像、随机或重置。盘轨、FX 和激光保持原位。 |
| NHS / FHS / CLASSIC | 分别选择 20 档流速、设定绿字或指定固定倍率。输入绿字会按当前 BPM 切到 FHS。 |
| SUDDEN+ / HIDDEN+ / LIFT | 分别调整上挡板、下挡板和判定线抬高量。以轨道高度的千分之一为单位，合计小于 1,000。 |
| IIDX 游戏界面 | 跟随乐曲目录，也可以切换同目录下的其他版本或关闭。 |
| SDVX | LANE SPEED 可设 1.00 到 10.00，HI-SPEED 可设 0.50× 到 8.00×。 |

变速时 FHS 保持倍率，点**重新锁定**可按当前 BPM 恢复目标绿字。SDVX 优先使用 VOX 指定的基准 BPM，未指定时采用持续时间最长的 BPM。谱面停顿、恒速滚动和手动流速指令只影响轨道。

音频默认 **1.0×**，可选 0.5×、0.75×、1.0×、1.25×、2.0×。谱面、BGA 和 Layer 跟随播放速度。

### 导出谱面视频

在预览区选择**导出谱面预览**，选取 480p、720p 或 1080p 和 60 或 120 fps，保存到游戏目录外。MP4 从头开始，保留当前难度、播放速度、画面和声音，隐藏播放控件。

- SDVX 竖屏导出，包含已开启的游戏界面、背景、特效和开场、结算动画。
- IIDX 将 BGA 和 Layer 放在所选画框的视频区。关闭游戏界面或缺少画框时，与谱面并排显示。BMS 包含键音。

### IIDX 版本选择

界面素材从乐曲所在的游戏目录读取。双目录中，`0` 对应双数代，`1` 对应单数代。程序读取各自的曲库来区分具体版本。例如，33 代目录里的 `0` 可能是 32 代或 34 代。无法确认时显示目录编号。程序不附带游戏画面素材。

分数、连击和血条按全 PG 模拟，长条尾也计入判定。

可自选 GREAT、挡板和盘面，动态挡板显示静帧。柱状图显示模拟 EX 分、个人最佳和目标分数。个人最佳手填 EX 分，目标可选等级线或自填。新版还支持 DJ 百分比、个人最佳及手填参考分。以个人最佳为目标时隐藏第三柱。单打可切换图表内外侧。双打默认显示四个视频窗口，开启图表后保留对侧的两个窗口。

### 乐曲资料

在包内素材列表中选择**完整乐曲预览**下方的**乐曲资料**。选择 IIDX 或 SDVX 的难度后，可放大或跳到指定小节段。每栏由下往上读，依次向右。点击 **PNG** 导出整张谱面，分辨率不受翻页和缩放影响。图片由本机谱面生成。

### SDVX 预览

在完整乐曲里打开**谱面预览**，右栏可调整竖屏画面。界面默认选用本机最新一代的素材。部分旧版仅有轨道，或缺少个别动画。程序不附带游戏画面素材。

- 轨道、谱面特效、音效、背景、Live2D 和 NEMSYS 可独立开关。旋钮预告按动画标签估算提前量，也可手动调整。部分谱面可开启**沉浸式Live2D**，让动画暂时隐藏信息面板。默认保留面板。
- 《MIXxION》开启谱面特效并匹配外部背景后，首次碎裂会出现花屏，最后的裂口会遮住上方轨道，持续到结算结束。
- 轨道的俯仰、距离和倾斜跟随谱面。整圈时轨道独立于 NEMSYS 转动，判定线跟随机台，长条和激光可延伸到线下。关闭**判定线**不影响判定时机。
- 旋钮长押时，光条每隔 50 毫秒谱面时间切换一次原版贴图，弯道处保持纹理连续。漏接时显示专用贴图。预览和导出使用 HDD 原始颜色和相同状态。
- 可选固定判定、随机预设或自定义。自定义会将勾选项的权重换算成百分比。点**重抽**生成新结果，拖进度或切换分数显示保留原判定。
- 默认显示普通分数、EX 分数和距当前 EX 满分的差值，可切换为仅 EX 或关闭。程序保留短键时刻，按本机曲库记录的 EX 满分校准持续判定数。预览结果为模拟值，长押和激光计数、血量及部分特效时序为估算。
- 判定位置有 OFF、LOWER、NORMAL、UPPER、UPPER+ 五档。EARLY/LATE 和毫秒数可分别开关。模拟的毫秒数限定在对应判定范围内。变速前会提示 BPM 升降方向。
- 谱面音效跟随判定。长条或激光漏判时，音效中断，到下一次命中恢复。关闭判定文字仍保留计分和音效。
- EXCESSIVE 和 MAXXIVE 可启用 **ARS**：EXCESSIVE 归零后切到 EFFECTIVE，MAXXIVE 依次切到 EXCESSIVE、EFFECTIVE。未启用 ARS 时血条不切换。关闭自动血量即可手动调整。特殊血条按所选版本列出。VARIATIVE 可选 I 至 V 级。
- 六、七代血量低于 10% 时显示两位小数，达到 10% 后显示一位，满血显示 100%。
- **INFINITY TRACK** 可设置剩余时间、挑战目标和重试条件。头像、ID、段位可自选或随机，VF 可手填。称号支持按名称或编号搜索、随机选择和关闭。
- 7 代资料卡可选带领航员的 ENJOY 或带雷达的 GACHI。六项数值可填 0–250.00，圆环对应 100，也可点**读取谱面雷达**。按回车或离开输入框提交。
- 准备时小节线滚动，结算时背景和轨道继续移动。普通通关或失败稍后显示 TRACK COMPLETE 或 TRACK CRASH。素材齐全时，UC、PUC 和 S-PUC 后稍作停顿再显示 TRACK COMPLETE。缺少领航员语音时尝试默认语音。开场和结算均可暂停、跳过或关闭。循环时先播完结算。5 代用普通分数板显示 EX，用 PUC 动画显示 S-PUC。

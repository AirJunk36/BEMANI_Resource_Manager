# Chart controls

Select **Full song preview** in a song package, choose a chart and enable **Chart preview**. For a BMS folder, select **Preview** on a chart in **Convert BMS**. Click the speed readout above the lanes to open the controls.

| Control | Effect |
|---|---|
| 1P / 2P / DP | Move the scratch side in single play. In double play, show either deck or both. |
| Lane order | Select two keys to swap them, or mirror, shuffle or reset a deck. Scratch, FX and laser tracks stay fixed. |
| NHS / FHS / CLASSIC | Pick one of 20 levels, set a green number or choose a fixed multiplier. Entering a green number switches to FHS at the current BPM. |
| SUDDEN+ / HIDDEN+ / LIFT | Cover the top or bottom, or raise the judgment line. Values are in thousandths of the lane height and must total less than 1,000. |
| SDVX | Set LANE SPEED from 1.00 to 10.00 or HI-SPEED from 0.50× to 8.00×. |

FHS holds its multiplier through BPM changes. **Re-lock** restores the target green number at the current BPM. SDVX uses the representative BPM in the VOX file when present, otherwise the longest sustained BPM. Stops, constant scroll and manual speed events affect the lanes independently of audio.

Audio defaults to **1.0×**. The player offers 0.5×, 0.75×, 1.0×, 1.25× and 2.0×. The chart, BGA and Layer follow playback. Export timing stays unchanged.

### SDVX preview

Open a full song and turn on **Chart preview**. The right panel controls the portrait view. It reads local, versioned resources and selects the newest available interface. Older installations can have only a lane or lack some animations. The viewer does not distribute playfield assets.

- Adjust track movement, visual effects, audio effects, background, Live2D and NEMSYS separately. The automatic laser warning uses the animation's loop and exit labels. Its lead time is adjustable.
- Choose a fixed judgment or a random preset. Custom weights are normalized across enabled outcomes. **Reroll** generates another run. Seeking and changing score panels keep the same judgments.
- Choose normal score, EX score, both or neither. The timeline preserves chip times and uses the local EX maximum, when available, to adjust the number of continuous ticks. These are simulated results. Hold and laser ticks, gauge recovery and some visual timings are estimates.
- **ARS** switches an empty EXCESSIVE or MAXXIVE gauge to EFFECTIVE. Turn off automatic gauge control to set a value manually. Special gauges follow the selected interface.
- **INFINITY TRACK** adds a configurable timer, challenge and retry settings. Choose or randomize the player card, name and rank, or enter VF. These settings only change the preview.
- Intro and ending animations are optional. With looping enabled the ending plays before the next intro. Version 5 falls back to its standard score panel for EX and its PUC animation for S-PUC.

## 简体中文

打开乐曲包的**完整乐曲预览**，选择谱面，勾选**谱面预览**。BMS 在**转换 BMS** 的谱面行点**预览**。点击轨道右上角的流速数值可打开设置。

| 控件 | 用法 |
|---|---|
| 1P / 2P / DP | 单打切换盘轨左右位置。双打可看左盘、右盘或双盘。 |
| 轨道顺序 | 点两个键交换位置，也可镜像、随机或重置。盘轨、FX 和激光保持原位。 |
| NHS / FHS / CLASSIC | 分别选择 20 档流速、设定绿字或指定固定倍率。输入绿字会按当前 BPM 切到 FHS。 |
| SUDDEN+ / HIDDEN+ / LIFT | 分别调整上挡板、下挡板和判定线抬高量。以轨道高度的千分之一为单位，合计小于 1,000。 |
| SDVX | LANE SPEED 可设 1.00 到 10.00，HI-SPEED 可设 0.50× 到 8.00×。 |

变速时 FHS 保持倍率，点**重新锁定**可按当前 BPM 恢复目标绿字。SDVX 优先使用 VOX 指定的基准 BPM，未指定时采用持续时间最长的 BPM。谱面停顿、恒速滚动和手动流速指令只影响轨道。

音频默认 **1.0×**，可选 0.5×、0.75×、1.0×、1.25×、2.0×。谱面、BGA 和 Layer 跟随播放器，导出保持原速。

### SDVX 预览

在完整乐曲里打开**谱面预览**，右栏可调整竖屏画面。界面默认选用本机最新一代的素材。部分旧版仅有轨道，或缺少个别动画。程序不附带游戏画面素材。

- 轨道、谱面特效、音效、背景、Live2D 和 NEMSYS 可独立开关。旋钮预告按动画标签估算提前量，也可手动调整。
- 可选固定判定、随机预设或自定义。自定义会将勾选项的权重换算成百分比。点**重抽**生成新结果，拖进度或切换分数显示保留原判定。
- 普通分数和 EX 分数可单独显示、同时显示或关闭。程序保留短键时刻，按本机曲库记录的 EX 满分校准持续判定数。预览结果为模拟值，长押和激光计数、血量及部分特效时序为估算。
- EXCESSIVE 和 MAXXIVE 可启用 **ARS**，归零后切到 EFFECTIVE。关闭自动血量即可手动调整。特殊血条按所选版本列出。
- **INFINITY TRACK** 可设置剩余时间、挑战目标和重试条件。头像、ID、段位可自选或随机，VF 可手填。修改只影响预览。
- 准备和结束动画分别开关。循环时先播放结算，再进入下一轮。5 代用普通分数板适配 EX，用 PUC 动画显示 S-PUC。

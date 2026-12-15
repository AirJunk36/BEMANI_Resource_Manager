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

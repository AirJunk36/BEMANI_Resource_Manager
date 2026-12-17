# Performance notes

## Changes

- Folder scans reuse directory-entry metadata and song lookups per directory.
  Each load still reads current file information.
- Compressed keysounds are decoded in batches of 24. Decoded PCM is reused
  across charts and sessions, with a 1 GiB / 12-hour cache limit.
- Single-clip Layers reuse their rendered image. Video encoding and rendering
  overlap with at most two pending frames.
- Image previews reuse decoded pixels, avoiding an intermediate PNG round trip.
  Track lookup and texture-cache accounting no longer scan the entire package.
- macOS package rows load lazily and image decoding runs in the background.
  Superseded selections are discarded before display.
- Title playback prefetches external textures with a memory budget. The macOS
  timeline updates independently of the resource lists.
- If a GPU readback is incomplete, the renderer copies the same target once
  more. A second failure falls back to CPU compositing for that frame using
  the existing draw list and masks. Animation and physics advance only once.
- Chart views locate visible notes and overlapping holds with binary search.
  Changing speed or lane settings reuses the current player and timeline.

## Measurements

These measurements use the same inputs and settings on an Apple M4.

| Operation | Before | After |
|---|---:|---:|
| Song labels for 11,692 files, warm filesystem, median | 0.101 s | 0.066 s |
| ICARUS full audio, separate empty PCM caches | 2.932 s | 2.648 s |
| 40 image previews from a 1,941-material package | 0.225 s | 0.098 s |
| Todestrieb BGA + Layer, 4 s, 720p/60 FPS, under profiling | 1.431 s | 1.109 s |
| entelecheia BGA + Layer, same settings | 2.388 s | 2.208 s |

The complete WAV hashes and all decoded image / video-frame RGBA bytes match.
Resolution, frame rate and encoding settings were unchanged. Label timings
exclude scanning and list drawing. Image timings cover the parsing core only.
Video probes were warmed. These samples do not predict whole-song timings
or performance on other disks and systems.

## Title playback

The native test measures delivered frames and the gap between deliveries.
Each Metal run on an Apple M4 lasted seven seconds at 1080p with a 60 FPS target.
The ranges span two runs after the changes.

| Package | FPS before | FPS after | 95th percentile gap before | After |
|---|---:|---:|---:|---:|
| 33, graphic/0 | 36.2 | 55.0–59.0 | 40 ms | 20–25 ms |
| 33, graphic/1 | 41.1 | 59.3–59.6 | 32 ms | 20 ms |
| RESIDENT in 31, graphic/0 | 22.8 | 57.7–59.3 | 54 ms | 19–20 ms |

Across two complete runs of RESIDENT, the averages were 59.3 and 59.8 FPS.
One gap reached 109 ms. Disk cache state and concurrent workloads can affect
these measurements.

## Preview switching

In a local 49-image pass over a version 33 title package, median image
selection time dropped from 3.20 ms to 0.74 ms. The pass took 438 ms,
down from 959 ms, excluding package opening. File cache state affects
these figures.

The SDVX preview loads versioned textures and display panels separately.
Timing, scoring and gauge state use the audio clock. macOS schedules audio
during the count-in. Live2D retains the last pose and physics state across
motion changes. Seeking to an uncached scene can still pause the artwork
briefly while it loads.

## Chart video and transitions

The native renderer alternates between two frame buffers. While it draws
one frame, the worker can encode the previous frame and prepare the next
background. Frame indices determine the video clock, including seeks
within a source movie. The native resolution, frame rate and codec
settings remain unchanged.

On one Apple silicon Mac, a KISKIL-LILLA MXM export took 112.0 s compared
with 182.9 s on the previous build. Both runs used the same local files,
720 × 1280 output, 60 fps, 2× playback and CRITICAL judgments. The two
74.57 s videos decoded to identical stereo audio. Visuals changed with
the updated camera, effects and HUD. Performance varies with the song
and hardware.

Preparing the first result frame during playback reduced the longest
observed interval around the transition from about 72 ms to 15.4 ms
or less in three short macOS trials. This measures the transition
window only.

## Validation

The core suite passed 326 tests on macOS using local IIDX and SDVX fixtures.
A separate local pass parsed 8,650 VOX charts and checked that the scroll
clock stayed monotonic across tempo changes, manual speeds and stops.
A rotation scan found 17,388 single spins and 34 triple spins. It counted
one continuous curve with 64 repeated markers as one gesture. The controller's
independent tilt and return during a spin are approximations.
The simulated maximum matched the local EX total on all 8,621 charts
that supplied one. Individual hold and laser tick times remain
estimates.
The IIDX test compared 20 ICARUS charts from versions 16, 22 and 33 with
the music event times across the 126–251 BPM range.
Native tests cover chart loading, seeking, playback rate, settings and
GPU rendering on macOS and Windows.

VANESSA alignment is checked against matching BGA pixels from GOLD, EMPRESS
and Resort Anthem. Isolated previews retain their authored coordinates.

Find benchmarks in `tools/benchmark_*.py` and regression tests in `tests/`.
Game fixtures are not distributed.

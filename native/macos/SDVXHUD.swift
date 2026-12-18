import AVKit
import SwiftUI

struct SDVXGauge: Codable, Equatable {
    static let normal = ["effective","excessive","maxxive"]
    static let types = normal + ["permissive","blastive","hexative","divine","variative"]
    var mode = "effective"
    var ars = false
    var automatic = true
    var percent = 100.0
    var variation: Int?
    var rank: Int {
        get { min(5,max(1,variation ?? 1)) }
        set { variation = newValue }
    }
    var simulation: String { mode == "variative" ? "variative_\(rank)" : mode }

    var supportsARS: Bool { mode == "excessive" || mode == "maxxive" }
    mutating func update() {
        percent = min(100,max(0,percent.rounded()))
        if supportsARS && ars && !automatic && percent == 0 {
            mode = mode == "maxxive" ? "excessive" : "effective"
        }
    }
    func value(count: Int, total: Int) -> Int {
        guard automatic else { return Int(percent) }
        guard mode == "effective" else { return 100 }
        return min(100,count * 1000 / max(1,total * 7))
    }
    static func percentage(_ value: Double, version: Int) -> String {
        let hp = Int(min(100,max(0,value))*100+1e-7)
        if version < 6 || hp == 10000 { return String(hp/100) }
        if hp >= 1000 { return "\(hp/100).\(hp/10%10)" }
        return "\(hp/100).\(hp/10%10)\(hp%10)"
    }
    static func label(_ mode: String) -> String {
        switch mode {
        case "excessive": return tr("EXCESSIVE RATE（挑战）")
        case "permissive": return tr("PERMISSIVE RATE（段位）")
        default: return mode.uppercased()+" RATE"
        }
    }
}

struct SDVXGaugeOptions: View {
    @ObservedObject var live: ChartLive
    let names: [String]

    private var gauge: Binding<SDVXGauge> {
        Binding(get:{ live.tuning.display.gauge },set:{ input in
            var value = input
            value.update()
            live.tuning.display.gauge = value
        })
    }
    var body: some View {
        VStack(alignment:.leading,spacing:8) {
            Text(tr("血条")).font(.headline)
            Picker(tr("血条"),selection:gauge.mode) {
                Text(tr("关闭血条")).tag("")
                ForEach(names.filter(SDVXGauge.normal.contains),id:\.self) { name in
                    Text(verbatim:SDVXGauge.label(name)).tag(name)
                }
                let special = names.filter { !SDVXGauge.normal.contains($0) }
                if !special.isEmpty {
                    Section(tr("特殊血条")) {
                        ForEach(special,id:\.self) { name in
                            Text(verbatim:SDVXGauge.label(name)).tag(name)
                        }
                    }
                }
            }.labelsHidden().frame(maxWidth:.infinity)
            if !gauge.wrappedValue.mode.isEmpty {
                if gauge.wrappedValue.mode == "variative" {
                    Picker("RANK",selection:gauge.rank) {
                        ForEach(1...5,id:\.self) { i in Text(verbatim:["I","II","III","IV","V"][i-1]).tag(i) }
                    }.pickerStyle(.segmented)
                }
                if gauge.wrappedValue.supportsARS { Toggle("ARS",isOn:gauge.ars) }
                Toggle(tr("自动血量"),isOn:gauge.automatic)
                if !gauge.wrappedValue.automatic {
                    TuningNumber(live:live,name:tr("血量"),range:0...100,step:1,value:gauge.percent)
                }
            }
        }.toggleStyle(.switch).controlSize(.small)
        .onChange(of:names,initial:true) { _, modes in
            let selected = gauge.wrappedValue.mode
            if !selected.isEmpty && !modes.contains(selected), let first = modes.first {
                gauge.mode.wrappedValue = first
            }
        }
    }
}

struct SDVXDisplayOptions: View {
    @Binding var selection: ChartTuning.Display
    private func timingChoice(_ title:String,_ value:Binding<Int>) -> some View {
        Picker(title,selection:value) {
            Text(tr("关闭显示")).tag(0)
            Text(tr("CRITICAL 及以下")).tag(1)
            Text(tr("NEAR 及以下")).tag(2)
        }
    }

    var body: some View {
        VStack(alignment:.leading,spacing:8) {
            Toggle(tr("判定线"),isOn:$selection.showRail)
                .accessibilityIdentifier("chart.rail")
            Toggle(tr("显示判定"),isOn:$selection.showJudgement)
            if selection.showJudgement {
                Picker(tr("判定位置"),selection:$selection.judgementPosition) {
                    Text(verbatim:"OFF").tag(1)
                    Text(verbatim:"LOWER").tag(2)
                    Text(verbatim:"NORMAL").tag(3)
                    Text(verbatim:"UPPER").tag(4)
                    Text(verbatim:"UPPER+").tag(5)
                }
            }
            Picker(tr("判定"),selection:$selection.judgement) {
                Text(verbatim:"NEAR").tag("near")
                Text(verbatim:"CRITICAL").tag("critical")
                Text(verbatim:"S-CRITICAL").tag("scritical")
                Text(tr("随机判定")).tag("random")
            }
            if selection.judgement == "near" {
                Picker("NEAR",selection:$selection.nearEarly) {
                    Text(verbatim:"EARLY").tag(true)
                    Text(verbatim:"LATE").tag(false)
                }.pickerStyle(.segmented).labelsHidden()
            }
            if selection.showJudgement {
                timingChoice("EARLY / LATE",$selection.timing)
                timingChoice("±ms",$selection.milliseconds)
                if selection.timing != 0 || selection.milliseconds != 0 {
                    Toggle(tr("互换早晚颜色"),isOn:$selection.invertTiming)
                }
            }
            SDVXRunOptions(display:$selection)
            Toggle("COMBO",isOn:$selection.combo)
            Toggle(tr("曲目信息"),isOn:$selection.information)
            if selection.information {
                Picker(tr("曲目模式"),selection:$selection.track) {
                    Text(verbatim:"INFINITY TRACK").tag(0)
                    Text(verbatim:"1st TRACK").tag(1)
                    Text(verbatim:"2nd TRACK").tag(2)
                    Text(verbatim:"3rd TRACK").tag(3)
                    Text(verbatim:"FINAL TRACK").tag(4)
                    Text(verbatim:"EX TRACK").tag(5)
                }.labelsHidden().accessibilityLabel(tr("曲目模式"))
            }
            Toggle(tr("曲绘和难度"),isOn:$selection.jacket)
            Toggle(tr("速度面板"),isOn:$selection.speed)
            if selection.speed { Toggle(tr("BPM 变更预告"),isOn:$selection.showNextBPM) }
            Toggle(tr("准备动画"),isOn:$selection.ready)
                .accessibilityIdentifier("sdvx.ready")
            Toggle(tr("结束动画"),isOn:$selection.ending)
                .accessibilityIdentifier("sdvx.ending")
        }.toggleStyle(.switch).controlSize(.small)
    }
}

/// Pause the animation, system cue and any remaining song audio together.
@MainActor
final class SDVXClipTransport: ObservableObject {
    @Published private(set) var active = false
    @Published private(set) var paused = false
    private(set) var duration = 0.0
    private(set) var ending = false
    private(set) var sound: AVAudioPlayer?
    private var cue: (path:String, job:Task<AVAudioPlayer?,Never>)?
    private var origin: Double?
    private var offset = 0.0, lastSample = 0.0
    private var parked: CheckedContinuation<Void,Never>?
    weak var surface: ChartCanvas?
    private weak var tail: AVPlayer?
    private var resumeTail = false
    private weak var scheduledPlayer: AVPlayer?
    private weak var scheduledItem: AVPlayerItem?
    private var previousWaits = true
    var scheduled: Bool { scheduledPlayer != nil }
    var scrolling: Bool { origin != nil }
    private var audioEnd: Double?

    func sceneTime(_ media: Double, rate: Double) -> Double {
        guard active, ending, let audioEnd else { return media }
        return media + max(0,elapsed-audioEnd)*rate
    }
    var elapsed: Double {
        guard let origin else { return offset }
        return max(offset,CACurrentMediaTime()-origin)
    }

    var introRemaining: Double {
        active && !ending ? max(0,duration-elapsed) : 0
    }

    func begin(ending: Bool, tail: AVPlayer? = nil) {
        self.ending = ending
        self.tail = tail
        audioEnd = ending && tail == nil ? 0 : nil
        active = true
    }

    func songFinished() {
        if ending && audioEnd == nil { audioEnd = elapsed }
        tail = nil
        resumeTail = false
    }

    // Opening the audio device can cost several display intervals. Hand off
    // one prepared player, with no file or device work on the display link.
    func prime(_ path: String?) {
        guard cue?.path != path else { return }
        cue?.job.cancel()
        cue = path.map { path in
            (path, Task.detached(priority:.userInitiated) {
                guard !Task.isCancelled, let sound = try? AVAudioPlayer(contentsOf:URL(fileURLWithPath:path)),
                      !Task.isCancelled, sound.prepareToPlay() else { return nil }
                return sound
            })
        }
    }

    func start(_ path: String?, duration: Double, player: AVPlayer) async throws {
        prime(path)
        let audio = await cue?.job.value
        try Task.checkCancellation()
        cue = nil
        sound = audio
        sound?.volume = player.isMuted ? 0 : player.volume
        self.duration = duration
        if !paused { resume() }
    }

    private func resume() {
        // Schedule the cue and the display from the same start. Sampling
        // currentTime once per draw otherwise quantizes motion to audio buffers.
        var start = CACurrentMediaTime()
        if let sound, offset < sound.duration {
            if offset > 0 { sound.currentTime = offset }
            let lead = 0.035
            let deviceStart = sound.deviceCurrentTime + lead
            if sound.play(atTime:deviceStart) {
                start = CACurrentMediaTime() + deviceStart - sound.deviceCurrentTime
            } else {
                sound.play()
                start = CACurrentMediaTime()
            }
        }
        origin = start - offset
        lastSample = start
        surface?.syncPlaybackClock()
    }

    // Audio route changes can move the device clock by several buffers.
    // Follow sustained drift in small steps, before scheduling the song.
    func alignToCue() {
        guard !scheduled, let sound, let origin else { return }
        let now = CACurrentMediaTime()
        guard now-lastSample >= 0.05, sound.isPlaying else { return }
        lastSample = now
        let drift = sound.currentTime-(now-origin)
        if abs(drift) > 0.012 && abs(drift) < 0.25 {
            self.origin = origin-min(0.003,max(-0.003,drift*0.20))
        }
    }

    // AVPlayer may take several audio buffers to start, even after preroll.
    // Anchor its first sample to the same host deadline as the last bar.
    func schedule(_ player: AVPlayer) {
        guard !ending, !scheduled, let origin, player.rate == 0, player.status == .readyToPlay,
              let item = player.currentItem, item.status == .readyToPlay else { return }
        let clock = CMClockGetTime(CMClockGetHostTimeClock())
        let remaining = origin+duration-CACurrentMediaTime()
        guard remaining > 0 else { return }
        scheduledPlayer = player
        scheduledItem = item
        previousWaits = player.automaticallyWaitsToMinimizeStalling
        player.automaticallyWaitsToMinimizeStalling = false
        let when = CMTimeAdd(clock,CMTime(seconds:remaining,preferredTimescale:1_000_000_000))
        player.setRate(player.defaultRate,time:.zero,atHostTime:when)
    }

    private func unschedule(cancel: Bool) {
        guard let player = scheduledPlayer else { return }
        if cancel, player.currentItem === scheduledItem { player.pause() }
        player.automaticallyWaitsToMinimizeStalling = previousWaits
        scheduledPlayer = nil
        scheduledItem = nil
    }

    func setPaused(_ value: Bool) {
        guard active, paused != value else { return }
        paused = value
        if value {
            offset = elapsed
            unschedule(cancel:true)
            origin = nil
            sound?.pause()
            if let tail, tail.rate > 0 {
                resumeTail = true
                tail.pause()
            }
            surface?.syncPlaybackClock()
        } else {
            if duration > 0 { resume() }
            if resumeTail, let tail {
                resumeTail = false
                tail.playImmediately(atRate:tail.defaultRate)
            }
            parked?.resume()
            parked = nil
        }
    }

    func waitUntilPlaying() async {
        if paused { await withCheckedContinuation { parked = $0 } }
    }

    func stop() {
        let interrupted = paused || elapsed < duration
        unschedule(cancel:interrupted)
        songFinished()
        if let retiring = sound {
            sound = nil
            if interrupted { retiring.stop() }
            else { Task.detached { retiring.stop() } }
        }
        parked?.resume()
        parked = nil
        offset = 0
        origin = nil
        duration = 0
        active = false
        paused = false
        surface?.syncPlaybackClock()
        surface = nil
    }
}

struct SDVXPlaybackBar: View {
    let player: AVPlayer
    let clip: SDVXClipTransport
    let skip: () -> Void

    var body: some View {
        // Keep AVPlayerView outside the clip's update scope. Reconfiguring
        // its native controls on the last note can stall several frames.
        NativeMediaPlayer(player:player)
            .overlay { SDVXClipControls(clip:clip,skip:skip) }
    }
}

private struct SDVXClipControls: View {
    @ObservedObject var clip: SDVXClipTransport
    let skip: () -> Void

    var body: some View {
        controls.opacity(clip.active ? 1 : 0)
            .allowsHitTesting(clip.active)
            .accessibilityHidden(!clip.active)
    }

    private var controls: some View {
        HStack(spacing:14) {
            Button { clip.setPaused(!clip.paused) } label: {
                Image(systemName:clip.paused ? "play.fill" : "pause.fill").frame(width:24,height:26)
            }
            .accessibilityLabel(tr(clip.paused ? "播放" : "暂停"))
            .accessibilityIdentifier("sdvx.clip.playPause")
            Text(tr(clip.ending ? "结束动画" : "准备动画")).font(.callout).fixedSize()
            TimelineView(.animation(minimumInterval:0.1,paused:!clip.active || clip.paused)) { _ in
                ProgressView(value:min(clip.elapsed,clip.duration),total:max(0.1,clip.duration))
                    .tint(.white).frame(maxWidth:.infinity)
            }
            Button(tr("跳过"),action:skip).accessibilityIdentifier("sdvx.clip.skip")
        }
        .padding(.horizontal,16).frame(maxWidth:.infinity,maxHeight:.infinity)
        .foregroundStyle(.white).buttonStyle(.borderless).background(Color(white:0.12))
    }
}

/// The catalog owns all file paths. Loading a different HUD does not invalidate
/// either the music player or the live background renderer.
@MainActor
final class SDVXHUD {
    let transport = SDVXClipTransport()
    let performance = SDVXPerformance()
    let profile = SDVXProfilePanel()
    private weak var surface: ChartCanvas?
    private weak var worker: Backend?
    private var job, intro: Task<Void,Never>?
    private var key = ""
    private var audio = ""
    private var version = 0
    private(set) var atlas: SDVXSkin?
    private(set) var readyImage: NSImage?
    private var played = false
    private struct PrimedClip {
        let name: String, crew: Int
        var frame: [String:Any]?
        var image: NSImage?
    }
    private var prepared: PrimedClip?
    private weak var pausedPlayer: AVPlayer?
    private var bpmText = "", speedText = ""
    private var lastBPM = -1.0, lastSpeed = -1.0

    func configure(_ view: ChartCanvas, data: ChartTimeline, tuning: ChartTuning) {
        performance.load(data,display:tuning.display,view:view)
        guard let info = data.stage, let theme = info.theme(tuning.stage.version),
              let core = data.skinCore else { return }
        surface = view
        worker = core
        profile.load(tuning.display.profile,audio:info.audio,version:theme.id,difficulty:info.difficulty ?? 0,core:core,view:view)
        let track = tuning.display.track
        let target = "\(info.chart)/\(theme.key)/\(track)"
        if endPosition != nil ? !tuning.display.ending : !tuning.display.ready { cancelClip(resume:true) }
        guard key != target else { return }
        job?.cancel()
        if version != theme.id || audio != info.audio {
            cancelClip(resume:true)
            atlas = nil
        }
        version = theme.id
        audio = info.audio
        key = target
        prepared = nil
        transport.prime(nil)
        job = Task { [weak self] in
            defer { if self?.key == target { self?.job = nil } }
            do {
                try await Task.sleep(for:.milliseconds(30))
                let atlas = try await core.decoded(SDVXSkin.Atlas.self,"sdvx_hud",[
                    "audio":info.audio,"chart":info.chart,"version":theme.id,"track":track])
                try Task.checkCancellation()
                let images = try await Task.detached(priority:.userInitiated) { try SDVXSkin(atlas) }.value
                guard !Task.isCancelled, self?.key == target else { return }
                self?.atlas = images
                self?.surface?.stage?.updateGauges(images)
                self?.surface?.needsDisplay = true
            } catch {
                guard !Task.isCancelled else { return }
                self?.atlas = nil
                self?.surface?.stage?.updateGauges(nil)
                self?.surface?.stage?.reportHUD(error)
            }
        }
    }

    private weak var awardedItem: AVPlayerItem?
    private var endPosition: Double?
    private var onFinish: (() -> Void)?

    func skipClip() { cancelClip(resume:true) }

    private func cancelClip(resume: Bool) {
        guard intro != nil else { return }
        intro?.cancel()
        intro = nil
        let wasPaused = transport.paused
        transport.stop()
        readyImage = nil
        let wasEnding = endPosition != nil
        let finish = onFinish
        onFinish = nil
        endPosition = nil
        let player = pausedPlayer
        pausedPlayer = nil
        surface?.needsDisplay = true
        if resume, !wasPaused, let player, player.rate == 0 {
            if let finish { finish() }
            else if !wasEnding { player.playImmediately(atRate:player.defaultRate) }
        }
    }

    private func outcome(_ display: ChartTuning.Display) -> String {
        let result = performance.run?.result ?? display.result
        let manual = !display.gauge.automatic && !display.gauge.mode.isEmpty
        if manual && (display.result == "crash" || result == "crash") { return display.result }
        return result
    }

    func movieOptions(_ display:ChartTuning.Display) async throws -> [String:Any] {
        await job?.value
        await performance.waitForLoad()
        await profile.waitForLoad()
        try Task.checkCancellation()
        guard let atlas else { return [:] }
        var options:[String:Any] = ["ready":display.ready && atlas.readySeconds > 0,
                                    "crew":profile.activeCrew]
        if display.ending && atlas.endSeconds > 0 {
            options["result"] = outcome(display)
        }
        return options
    }

    private func prepare(_ result:String?) {
        guard let worker, let atlas, version >= 5 else { return }
        let crew = result == nil ? 0 : profile.activeCrew
        let name = result ?? "ready"
        if prepared?.name == name && prepared?.crew == crew { return }
        guard (result == nil ? atlas.readySeconds : atlas.endSeconds) > 0 else { return }
        prepared = PrimedClip(name:name,crew:crew)
        var request: [String:Any] = ["audio":audio,"version":version,"crew":crew,"prepare":true,"seconds":0]
        if let result { request["result"] = result }
        Task { [weak self, key] in
            guard self?.key == key else { return }
            let response = try? await worker.request(result == nil ? "sdvx_ready_frame" : "sdvx_end_frame",request)
            guard let self, self.key == key, self.prepared?.name == name, self.prepared?.crew == crew,
                  self.transport.duration == 0 else { return }
            self.transport.prime(response?["audio_path"] as? String)
            // Copy the shared ring slot now. It can be reused long before
            // the last note, when we need the first frame and cue together.
            if let response, let frame = try? decode(PreviewInfo.self,response),
               let image = try? RawFrameReader().image(frame) {
                self.prepared?.frame = response
                self.prepared?.image = image
            }
        }
    }

    func update(_ player:AVPlayer, at time:Double, enabled:Bool,
                display:ChartTuning.Display = .init(),duration:Double = 0,playEnd:Double = 0) {
        if time > 0.5 { played = false }
        let boundary = playEnd > 0 ? playEnd : duration
        if let endPosition {
            if time < endPosition-0.05 || player.currentItem !== awardedItem {
                cancelClip(resume:false)
            }
            return
        }
        if time < boundary-0.05 { awardedItem = nil }
        if intro != nil {
            if (player.rate > 0 && !transport.scheduled) || time > 0.5 || !enabled { cancelClip(resume:!enabled) }
            return
        }
        if player.rate > 0, display.ending, time > 0.5, boundary > 0, boundary-time < 8,
           let item = player.currentItem, item !== awardedItem {
            if playEnd > 0, time >= playEnd, version >= 5, worker != nil {
                awardedItem = item
                endPosition = playEnd
                playClip(player,result:outcome(display))
                return
            }
            prepare(outcome(display))
        } else if enabled && !played && time < 0.15 && player.rate == 0 {
            prepare(nil)
        }
        guard enabled, !played, time < 0.15, player.rate > 0, version >= 5,
              worker != nil, player.currentItem != nil else { return }
        played = true
        player.pause()
        if time > 0 { player.seek(to:.zero,toleranceBefore:.zero,toleranceAfter:.zero) }
        playClip(player, result:nil)
    }

    // Media may finish before, during or after the result animation. Loop
    // only when both have finished, and never restart the same award.
    func end(_ player: AVPlayer, display: ChartTuning.Display, then: @escaping () -> Void) {
        if let item = player.currentItem, awardedItem === item {
            transport.songFinished()
            if endPosition != nil { onFinish = then }
            else { then() }
            return
        }
        guard display.ending, version >= 5, worker != nil, player.currentItem != nil else {
            then()
            return
        }
        guard intro == nil else { return }
        player.pause()
        awardedItem = player.currentItem
        endPosition = player.currentTime().seconds
        onFinish = then
        playClip(player,result:outcome(display))
    }

    private func playClip(_ player: AVPlayer, result: String?) {
        guard let worker, let item = player.currentItem else { return }
        pausedPlayer = player
        transport.surface = surface
        transport.begin(ending:result != nil,tail:result != nil && player.rate > 0 ? player : nil)
        intro = Task { [weak self, weak player] in
            guard let self, let player else { return }
            await job?.value
            guard !Task.isCancelled else { return }
            defer { if !Task.isCancelled { cancelClip(resume:player.currentItem === item) } }
            guard let atlas else { return }
            let crew = result == nil ? 0 : profile.activeCrew
            var request: [String:Any] = ["audio":audio,"version":version,"crew":crew]
            var duration: Double
            var rate = 60.0, latency = 0.0, pictureEnd = Double.infinity
            if var outcome = result {
                let durations = atlas.endDurations
                if outcome == "perfect_s" && durations[outcome] == nil { outcome = "perfect" }
                if durations[outcome] == nil && outcome != "crash" { outcome = "complete" }
                duration = durations[outcome] ?? atlas.endSeconds
                request["result"] = outcome
            } else {
                duration = atlas.readySeconds
            }
            guard duration > 0 else { return }
            let reader = RawFrameReader()
            var first = true
            do {
                while !Task.isCancelled, player.currentItem === item, result != nil || player.rate == 0 || transport.scheduled {
                    if !first, transport.paused {
                        await transport.waitUntilPlaying()
                        continue
                    }
                    transport.alignToCue()
                    let elapsed = transport.elapsed
                    if elapsed >= duration { break }
                    if elapsed >= pictureEnd {
                        // No frame requests in the uncovered count-in. The display
                        // link keeps scrolling while AVPlayer warms the first buffer.
                        if readyImage != nil {
                            readyImage = nil
                            surface?.needsDisplay = true
                            if player.status == .readyToPlay, item.status == .readyToPlay {
                                player.preroll(atRate:player.defaultRate) { _ in }
                            }
                        }
                        let remaining = duration-elapsed
                        if remaining > 0.35 {
                            try await Task.sleep(for:.seconds(remaining-0.35))
                        } else {
                            transport.schedule(player)
                            try await Task.sleep(for:.seconds(max(0,duration-transport.elapsed)))
                        }
                        continue
                    }
                    let instant = first ? 0 : max(0.000001,elapsed+latency)
                    request["seconds"] = instant
                    let issued = CACurrentMediaTime()
                    let frame: [String:Any]
                    let cached = first ? prepared : nil
                    if first { prepared = nil }
                    var primed: NSImage?
                    if let cached, cached.crew == crew, cached.name == (request["result"] as? String ?? "ready"),
                       let packet = cached.frame {
                        frame = packet
                        primed = cached.image
                    } else {
                        frame = try await worker.request(result == nil ? "sdvx_ready_frame" : "sdvx_end_frame",request)
                    }
                    try Task.checkCancellation()
                    guard player.currentItem === item, result != nil || player.rate == 0 else { return }
                    if transport.paused && !first { continue }
                    if frame["kind"] as? String == "raw" {
                        readyImage = try primed ?? reader.image(decode(PreviewInfo.self,frame))
                        if surface?.isAdvancing != true { surface?.needsDisplay = true }
                    }
                    if first {
                        if let seconds = frame["clip_seconds"] as? Double, seconds > 0, seconds <= 30 { duration = seconds }
                        if let fps = frame["clip_fps"] as? Double { rate = min(240,max(1,fps)) }
                        if result == nil, let seconds = frame["clip_visual"] as? Double, seconds > 0 {
                            pictureEnd = min(seconds,duration)
                        }
                        try await transport.start(frame["audio_path"] as? String,duration:duration,player:player)
                        first = false
                    } else {
                        latency = latency*0.75+min(0.025,CACurrentMediaTime()-issued)*0.25
                    }
                    let next = (floor(instant*rate)+1)/rate-latency
                    let delay = next-transport.elapsed
                    if delay > 0 { try await Task.sleep(for:.seconds(delay)) }
                }
            } catch {
                if !Task.isCancelled { surface?.stage?.reportHUD(error) }
            }
        }
    }

    func stop() {
        profile.stop()
        performance.stop()
        job?.cancel()
        job = nil
        cancelClip(resume:false)
        surface = nil
        worker = nil
        atlas = nil
        prepared = nil
        transport.prime(nil)
        key = ""
        awardedItem = nil
        played = false
    }

    func draw(_ ctx:CGContext, field:CGRect, data:ChartTimeline, time:Double, duration:Double,
              tuning:ChartTuning, shift:Double, combo:Bool) {
        guard tuning.display.hud, let hud = atlas else { return }
        let unit = field.width/1080
        ctx.saveGState()
        defer { ctx.restoreGState() }
        ctx.clip(to:field)
        ctx.translateBy(x:field.minX,y:field.minY+shift*field.height)
        ctx.scaleBy(x:unit,y:unit)
        func box(_ name:String) -> CGRect? {
            guard let b = hud.layout[name], b.count == 4 else { return nil }
            return CGRect(x:b[0],y:b[1],width:b[2],height:b[3])
        }
        func draw(_ name:String, _ rect:CGRect? = nil, alpha:Double = 1) {
            guard let image = hud[name], let b = rect ?? box(name) else { return }
            ctx.saveGState()
            ctx.setAlpha(alpha)
            ctx.translateBy(x:b.minX,y:b.maxY)
            ctx.scaleBy(x:1,y:-1)
            ctx.draw(image,in:CGRect(origin:.zero,size:b.size))
            ctx.restoreGState()
        }
        let run = performance.run
        let row = run?.current(time)
        let count = run != nil ? Int(row?[2] ?? 0) : lowerBound(data.chain.count) { data.chain[$0] > time }
        func coloredNumber(_ text:String, _ name:String, _ color:String, alpha:Double = 1, yOffset:Double = 0) {
            guard let r = box(name)?.offsetBy(dx:0,dy:yOffset) else { return }
            var x = r.maxX
            let advance = name.hasPrefix("timing_ms") ? r.width/4.5 : r.height
            for c in text.reversed() {
                let w = advance*(c == "." ? 0.29 : c == "m" ? 0.86 : 0.67)
                x -= w
                draw("cue_"+color+"_"+String(c),CGRect(x:x,y:r.minY,width:w,height:r.height),alpha:alpha)
            }
        }
        if combo {
            let style = tuning.display
            let cueOffset:Double = switch style.judgementPosition {
            case 2: 228
            case 3: -1
            case 4: -264
            case 5: -489
            default: 0
            }
            let threshold = style.timing * style.milliseconds == 0 ? max(style.timing,style.milliseconds) : min(style.timing,style.milliseconds)
            let pulse = hud.layout["early_pulse"]
            let duration = pulse.map { Double(($0.count-1)/3)/$0[0] } ?? 1
            if style.showJudgement, style.judgementPosition > 1,
               let hit = run?.feedback(time,threshold:threshold,duration:duration) {
                let grade = Int(hit[1])
                let word = style.timing > 0 && grade >= style.timing
                let offset = style.milliseconds > 0 && grade >= style.milliseconds
                let early = style.judgement == "near" ? style.nearEarly : hit[2] < 0
                let color = early != style.invertTiming ? "red" : "blue"
                let age = time-hit[0], alpha = min(1,(duration-age)*10)
                if word {
                    let key = early ? "early" : "late"
                    if let rect = box(offset ? key+"_pair" : key)?.offsetBy(dx:0,dy:cueOffset) {
                        let label = key+"_"+color
                        if let curve = hud.layout[key+"_pulse"], curve.count >= 4 {
                            let f = min(curve.count-3,1+3*Int(age*curve[0]))
                            let inset = (1-curve[f+2])/2
                            ctx.setBlendMode(.plusLighter)
                            draw(label,rect,alpha:curve[f])
                            draw(label,rect.insetBy(dx:rect.width*inset,dy:rect.height*inset),alpha:curve[f+1])
                            ctx.setBlendMode(.normal)
                        } else { draw(label,rect,alpha:alpha) }
                    }
                }
                if offset {
                    let ms = Int(abs(hit[2]))
                    coloredNumber((early ? "-" : "+")+"\(ms/10).\(ms%10)ms",word ? "timing_ms_pair" : "timing_ms",color,alpha:alpha,yOffset:cueOffset)
                }
            }
            guard tuning.display.combo, count > 0 || version >= 5, let slot = box("count") else { return }
            let elapsed = count == 0 ? Double.infinity : time-(row?[0] ?? data.chain[count-1])
            let scale = 1+0.06*max(0,1-elapsed/0.085)
            let digits = version >= 5 ? String(format:"%04d",count) : String(count)
            let padding = digits.count-String(count).count
            let w = slot.width*scale,h = slot.height*scale
            var x = slot.minX-w*Double(digits.count)/2
            let broken = row.map { $0.count > 10 && $0[10] != 0 } ?? false
            draw("chain",alpha:version >= 6 ? 0.7 : 1)
            for (i,digit) in digits.enumerated() {
                let key = broken && hud["alt_\(digit)"] != nil ? "alt_\(digit)" : "digit_\(digit)"
                draw(key,CGRect(x:x,y:slot.midY-h/2,width:w,height:h),alpha:i < padding ? 0.29 : 1)
                x += w
            }
            return
        }
        draw("base")
        if tuning.display.information {
            draw("bed")
            if let bar = box("progress") {
                let distance = duration > 0 ? bar.width*min(1,time/duration) : 0
                ctx.saveGState()
                ctx.clip(to:CGRect(x:bar.minX,y:bar.minY,width:distance,height:bar.height))
                draw("progress")
                ctx.restoreGState()
                if let point = box("point") { draw("point",point.offsetBy(dx:distance,dy:0)) }
            }
            draw("title")
            if let window = box("song_window"), let text = box("song_text"),
               let scroll = hud.layout["song_scroll"], scroll.count == 3 {
                let speed = scroll[0], hold = scroll[1], travel = text.width+scroll[2]
                let elapsed = time.truncatingRemainder(dividingBy:hold+travel/speed)
                let offset = max(0,elapsed-hold)*speed
                ctx.saveGState()
                ctx.clip(to:window)
                draw("song_text",text.offsetBy(dx:-offset,dy:0))
                if travel-offset < window.width {
                    draw("song_text",text.offsetBy(dx:travel-offset,dy:0))
                }
                ctx.restoreGState()
            }
        }
        func number(_ text:String,_ name:String, offset:Double = 0) {
            guard let r = box(name) else { return }
            if name == "gauge_number", let cells = hud.layout["gauge_cells"], cells.count == 3 {
                // Reserve the width of the widest case (99.9) so digits
                // stay the same size at both precision changes.
                let unit = r.width/(2+cells[1]+cells[2])
                var x = r.maxX
                let decimal = text.firstIndex(of:".") ?? text.endIndex
                for i in text.indices.reversed() {
                    let slot = i == decimal ? 1 : i > decimal ? 2 : 0
                    let w = unit*cells[slot]
                    x -= w
                    let key = slot == 1 ? "gauge_num_dot" : (slot == 2 ? "gauge_frac_" : "gauge_num_")+String(text[i])
                    draw(key,CGRect(x:x,y:r.minY+offset,width:w,height:r.height))
                }
                return
            }
            var x = r.maxX
            for char in text.reversed() {
                let w = r.height*(char == "." ? 0.30 : version == 5 && name != "gauge_number" ? 0.875 : version >= 6 && name != "gauge_number" ? 0.70 : 0.64)
                x -= w
                let key = name == "gauge_number" && hud["gauge_num_\(char)"] != nil ? "gauge_num_\(char)" : "speed_\(char)"
                draw(char == "." ? "speed_dot" : key,CGRect(x:x,y:r.minY+offset,width:w,height:r.height))
            }
        }
        let panel = tuning.display.score
        if !panel.isEmpty, hud[panel] != nil {
            draw(panel)
            func digits(_ text:String, _ name:String, _ prefix:String, _ slots:Int) {
                guard let rect = box(name) else { return }
                let delta = prefix == "delta_"
                let w = delta ? min(rect.height*0.95,rect.width/CGFloat(text.count)) : rect.width/CGFloat(slots)
                var x = delta ? rect.midX+w*CGFloat(text.count)/2 : rect.maxX
                for c in text.reversed() {
                    x -= w
                    draw(prefix+String(c),CGRect(x:x,y:rect.minY,width:w,height:rect.height))
                }
            }
            let score = String(format:"%08d",Int(row?[3] ?? 0))
            let ex = String(Int(row?[4] ?? 0))
            if panel == "score_only_ex" {
                let hasMax = hud["max_panel"] != nil
                digits(String(format:"%05d",Int(row?[4] ?? 0)),hasMax ? "ex_number" : "score_number",hasMax ? "ex_main_" : "score_",hasMax ? 5 : 8)
                if hasMax {
                    draw("max_panel")
                    let lost = row.flatMap { $0.count > 9 ? Int($0[9]) : nil } ?? 0
                    digits("-"+String(lost),"max_delta","delta_",6)
                }
            }
            else if box("score_head") != nil {
                digits(String(score.prefix(4)),"score_head","score_",4)
                digits(String(score.suffix(4)),"score_tail","score_tail_",4)
            } else { digits(score,"score_number","score_",8) }
            let best = Int(row?[7] ?? 0)
            digits(version >= 5 ? String(format:"%04d",best) : String(best),"score_chain","score_small_",4)
            if panel == "score_ex", hud["max_both"] != nil {
                draw("max_both")
                let lost = row.flatMap { $0.count > 9 ? Int($0[9]) : nil } ?? 0
                digits("-"+String(lost),"both_delta","delta_",6)
            }
            if panel == "score_ex" { digits(ex,"score_extra",hud["ex_small_0"] == nil ? "score_small_" : "ex_small_",5) }
        }
        var gauge = tuning.display.gauge
        let arsEnabled = gauge.ars && gauge.supportsARS
        let initialGauge = gauge.mode
        if arsEnabled && gauge.automatic, let row {
            let stage = Int(row[6])
            if initialGauge == "maxxive" {
                gauge.mode = stage >= 2 ? "effective" : stage == 1 ? "excessive" : initialGauge
            } else if initialGauge == "excessive", stage >= 1 {
                gauge.mode = "effective"
            }
        }
        if !gauge.mode.isEmpty, hud["gauge_"+gauge.mode] != nil {
            let percent = gauge.automatic && row != nil
                ? (run?.gauge(time,initial:initialGauge == "effective" ? 0 : 100) ?? row![5])
                : Double(gauge.value(count:count,total:data.chain.count))
            let fraction = percent/100
            let ars = arsEnabled && gauge.mode != "effective" && hud["gauge_"+gauge.mode+"_ars"] != nil
            let mode = gauge.mode + (ars ? "_ars" : "")
            let fill = mode == "effective" && percent >= 70 ? "clear" : mode
            let key = "gauge_fill_" + (hud["gauge_fill_"+fill] == nil ? gauge.mode : fill)
            draw("gauge_back")
            if fraction > 0, let bar = box(key) {
                ctx.saveGState()
                ctx.clip(to:CGRect(x:bar.minX,y:bar.maxY-bar.height*fraction,width:bar.width,height:bar.height*fraction))
                draw(key)
                ctx.restoreGState()
            }
            draw("gauge_"+mode)
            if gauge.mode == "variative" {
                for i in 1...gauge.rank { draw("rank_\(i)") }
            }
            let offset = (1-fraction)*(box("gauge_travel")?.height ?? (version == 5 ? 496 : 500))
            if let tag = box("gauge_tag") { draw("gauge_tag",tag.offsetBy(dx:0,dy:offset)) }
            number(SDVXGauge.percentage(percent,version:version),"gauge_number",offset:offset)
        }
        profile.draw(tuning.display.profile,time:time,premium:tuning.display.track == 0,context:ctx)
        if tuning.display.speed {
            draw("speed")
            let segment = data.segment(at:time)
            let speed = tuning.readout(data,bpm:segment[3]*60)
            if segment[2] != lastBPM || speed != lastSpeed {
                lastBPM = segment[2]; lastSpeed = speed
                bpmText = String(Int(lastBPM.rounded()))
                speedText = String(format:"%.2f",speed)
            }
            number(bpmText,"bpm")
            number(speedText,"lane")
            if tuning.display.showNextBPM, let next = data.upcomingBPM(at:time) {
                let color = next[2] > segment[2] ? "red" : "blue"
                let scroll = tuning.readout(data,bpm:next[3]*60)
                coloredNumber(String(Int(next[2].rounded())),"next_bpm",color)
                coloredNumber(String(format:"%.2f",scroll),"next_lane",color)
            }
        }
        if tuning.display.jacket { draw("jacket") }
    }
}

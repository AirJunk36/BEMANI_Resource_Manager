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
        if supportsARS && ars && !automatic && percent == 0 { mode = "effective" }
    }
    func value(count: Int, total: Int) -> Int {
        guard automatic else { return Int(percent) }
        guard mode == "effective" else { return 100 }
        return min(100,count * 1000 / max(1,total * 7))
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

/// The song player stays parked at the boundary during a transition.
/// Pause parks the animation clock and its short cue at the same offset.
@MainActor
final class SDVXClipTransport: ObservableObject {
    @Published private(set) var active = false
    @Published private(set) var paused = false
    private(set) var duration = 0.0
    private(set) var ending = false
    private(set) var sound: AVAudioPlayer?
    private var origin: Double?
    private var offset = 0.0
    private var parked: CheckedContinuation<Void,Never>?
    var elapsed: Double {
        guard let origin else { return offset }
        let wall = CACurrentMediaTime() - origin
        if let sound, sound.isPlaying {
            let audio = sound.currentTime
            if audio.isFinite, abs(wall-audio) < 0.25 { return max(0,audio) }
        }
        return wall
    }

    var introRemaining: Double {
        active && !ending ? max(0,duration-elapsed) : 0
    }

    func begin(ending: Bool) {
        self.ending = ending
        active = true
    }

    func start(_ path: String?, duration: Double, player: AVPlayer) {
        self.duration = duration
        if let path {
            sound = try? AVAudioPlayer(contentsOf:URL(fileURLWithPath:path))
            sound?.volume = player.isMuted ? 0 : player.volume
            sound?.prepareToPlay()
        }
        if !paused { resume() }
    }

    private func resume() {
        origin = CACurrentMediaTime() - offset
        if let sound, offset < sound.duration {
            sound.currentTime = offset
            sound.play()
        }
    }

    func setPaused(_ value: Bool) {
        guard active, paused != value else { return }
        paused = value
        if value {
            offset = elapsed
            origin = nil
            sound?.pause()
        } else {
            if duration > 0 { resume() }
            parked?.resume()
            parked = nil
        }
    }

    func waitUntilPlaying() async {
        if paused { await withCheckedContinuation { parked = $0 } }
    }

    func stop() {
        sound?.stop()
        sound = nil
        parked?.resume()
        parked = nil
        offset = 0
        origin = nil
        duration = 0
        active = false
        paused = false
    }
}

struct SDVXPlaybackBar: View {
    let player: AVPlayer
    @ObservedObject var clip: SDVXClipTransport
    let skip: () -> Void

    var body: some View {
        if clip.active {
            HStack(spacing:14) {
                Button { clip.setPaused(!clip.paused) } label: {
                    Image(systemName:clip.paused ? "play.fill" : "pause.fill").frame(width:24,height:26)
                }
                .accessibilityLabel(tr(clip.paused ? "播放" : "暂停"))
                .accessibilityIdentifier("sdvx.clip.playPause")
                Text(tr(clip.ending ? "结束动画" : "准备动画")).font(.callout).fixedSize()
                TimelineView(.periodic(from:.now,by:0.1)) { _ in
                    ProgressView(value:min(clip.elapsed,clip.duration),total:max(0.1,clip.duration))
                        .tint(.white).frame(maxWidth:.infinity)
                }
                Button(tr("跳过"),action:skip).accessibilityIdentifier("sdvx.clip.skip")
            }
            .padding(.horizontal,16).frame(maxWidth:.infinity,maxHeight:.infinity)
            .foregroundStyle(.white).buttonStyle(.borderless).background(.ultraThinMaterial)
        } else {
            NativeMediaPlayer(player:player)
        }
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
    private var prepared: (result:String,crew:Int)?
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
        let finish = onFinish
        onFinish = nil
        endPosition = nil
        let player = pausedPlayer
        pausedPlayer = nil
        surface?.needsDisplay = true
        if resume, !wasPaused, let player, player.rate == 0 {
            if let finish { finish() }
            else { player.playImmediately(atRate:player.defaultRate) }
        }
    }

    private func outcome(_ display: ChartTuning.Display) -> String {
        let result = performance.run?.result ?? display.result
        let manual = !display.gauge.automatic && !display.gauge.mode.isEmpty
        if manual && (display.result == "crash" || result == "crash") { return display.result }
        return result
    }

    private func prepare(_ result:String?) {
        guard let worker, let atlas, version >= 5 else { return }
        let crew = result == nil ? 0 : profile.activeCrew
        let name = result ?? "ready"
        if prepared?.result == name && prepared?.crew == crew { return }
        guard (result == nil ? atlas.readySeconds : atlas.endSeconds) > 0 else { return }
        prepared = (name,crew)
        var request: [String:Any] = ["audio":audio,"version":version,"crew":crew,"prepare":true]
        if let result { request["result"] = result }
        Task { [weak self, key] in
            guard self?.key == key else { return }
            _ = try? await worker.request(result == nil ? "sdvx_ready_frame" : "sdvx_end_frame",request)
        }
    }

    func update(_ player:AVPlayer, at time:Double, enabled:Bool,
                display:ChartTuning.Display = .init(),duration:Double = 0) {
        if time > 0.5 { played = false }
        if let endPosition {
            if player.rate > 0 || abs(time-endPosition) > 0.25 { cancelClip(resume:false) }
            return
        }
        if intro != nil {
            if player.rate > 0 || time > 0.5 || !enabled { cancelClip(resume:!enabled) }
            return
        }
        if player.rate > 0 && display.ending && time > 0.5 && duration > 0 && duration-time < 8 {
            prepare(outcome(display))
        } else if enabled && !played && time < 0.15 && player.rate == 0 {
            prepare(nil)
        }
        guard enabled, !played, time < 0.15, player.rate > 0, version >= 5,
              worker != nil, player.currentItem != nil else { return }
        played = true
        player.pause()
        player.seek(to:.zero,toleranceBefore:.zero,toleranceAfter:.zero)
        playClip(player, result:nil)
    }

    func end(_ player: AVPlayer, display: ChartTuning.Display, then: @escaping () -> Void) {
        guard display.ending, version >= 5, worker != nil, player.currentItem != nil else {
            then()
            return
        }
        guard intro == nil else { return }
        player.pause()
        endPosition = player.currentTime().seconds
        onFinish = then
        playClip(player,result:outcome(display))
    }

    private func playClip(_ player: AVPlayer, result: String?) {
        guard let worker, let item = player.currentItem else { return }
        pausedPlayer = player
        transport.begin(ending:result != nil)
        intro = Task { [weak self, weak player] in
            guard let self, let player else { return }
            await job?.value
            guard !Task.isCancelled else { return }
            defer { if !Task.isCancelled { cancelClip(resume:player.currentItem === item) } }
            guard let atlas else { return }
            var request: [String:Any] = ["audio":audio,"version":version,"crew":profile.activeCrew]
            var duration: Double
            var rate = 60.0, latency = 0.0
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
                while !Task.isCancelled, player.currentItem === item, player.rate == 0 {
                    if !first, transport.paused {
                        await transport.waitUntilPlaying()
                        continue
                    }
                    let elapsed = transport.elapsed
                    if elapsed >= duration { break }
                    let instant = first ? 0 : max(0.000001,elapsed+latency)
                    request["seconds"] = instant
                    let issued = CACurrentMediaTime()
                    let frame = try await worker.request(result == nil ? "sdvx_ready_frame" : "sdvx_end_frame",request)
                    try Task.checkCancellation()
                    guard player.currentItem === item, player.rate == 0 else { return }
                    if transport.paused && !first { continue }
                    if frame["kind"] as? String == "raw" {
                        readyImage = try reader.image(decode(PreviewInfo.self,frame))
                        surface?.needsDisplay = true
                    }
                    if first {
                        if let seconds = frame["clip_seconds"] as? Double, seconds > 0, seconds <= 30 { duration = seconds }
                        if let fps = frame["clip_fps"] as? Double { rate = min(240,max(1,fps)) }
                        transport.start(frame["audio_path"] as? String,duration:duration,player:player)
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
        key = ""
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
        func coloredNumber(_ text:String, _ name:String, _ color:String, alpha:Double = 1) {
            guard let r = box(name) else { return }
            var x = r.maxX
            for c in text.reversed() {
                let w = r.height*(c == "." ? 0.29 : c == "m" ? 0.86 : 0.67)
                x -= w
                draw("cue_"+color+"_"+String(c),CGRect(x:x,y:r.minY,width:w,height:r.height),alpha:alpha)
            }
        }
        if combo {
            let style = tuning.display
            if style.showJudgement, style.judgementPosition > 1, let hit = run?.feedback(time) {
                ctx.saveGState()
                ctx.translateBy(x:0,y:Double(3-style.judgementPosition)*32)
                defer { ctx.restoreGState() }
                let grade = Int(hit[1])
                let early = style.judgement == "near" ? style.nearEarly : hit[2] < 0
                let color = early != style.invertTiming ? "red" : "blue"
                let age = time-hit[0], alpha = min(1,(0.24-age)*10)
                if style.timing > 0 && grade >= style.timing {
                    let key = early ? "early" : "late"
                    if let rect = box(key) {
                        let pulse = max(0,1-age/0.065)
                        draw(key+"_"+color,rect.insetBy(dx:-3*pulse,dy:-4*pulse),alpha:alpha)
                    }
                }
                if style.milliseconds > 0 && grade >= style.milliseconds {
                    let ms = Int(abs(hit[2]))
                    coloredNumber((early ? "-" : "+")+"\(ms/10).\(ms%10)ms","timing_ms",color,alpha:alpha)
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
        }
        func number(_ text:String,_ name:String, offset:Double = 0) {
            guard let r = box(name) else { return }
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
                let w = rect.width/CGFloat(slots)
                var x = rect.maxX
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
        if gauge.automatic && row?[6] == 1 { gauge.mode = "effective" }
        if !gauge.mode.isEmpty, hud["gauge_"+gauge.mode] != nil {
            let percent = gauge.automatic && row != nil ? Int(row![5]) : gauge.value(count:count,total:data.chain.count)
            let fraction = Double(percent)/100
            let ars = gauge.ars && gauge.supportsARS && hud["gauge_"+gauge.mode+"_ars"] != nil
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
            number(String(percent),"gauge_number",offset:offset)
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

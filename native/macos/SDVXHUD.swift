import AVKit
import SwiftUI

struct SDVXGauge: Codable, Equatable {
    static let normal = ["effective","excessive","maxxive"]
    static let types = normal + ["permissive","blastive","hexative","divine","variative"]
    var mode = "effective"
    var ars = false
    var automatic = true
    var percent = 100.0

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

    var body: some View {
        VStack(alignment:.leading,spacing:8) {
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
            Toggle(tr("准备动画"),isOn:$selection.ready)
                .accessibilityIdentifier("sdvx.ready")
            Toggle(tr("结束动画"),isOn:$selection.ending)
                .accessibilityIdentifier("sdvx.ending")
        }.toggleStyle(.switch).controlSize(.small)
    }
}

/// The catalog owns all file paths. Loading a different HUD does not invalidate
/// either the music player or the live background renderer.
@MainActor
final class SDVXHUD {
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
    private weak var pausedPlayer: AVPlayer?
    private var rate: Float = 1
    private var bpmText = "", speedText = ""
    private var lastBPM = -1.0, lastSpeed = -1.0

    func configure(_ view: ChartCanvas, data: ChartTimeline, tuning: ChartTuning) {
        performance.load(data,display:tuning.display,view:view)
        guard let info = data.stage, let theme = info.theme(tuning.stage.version),
              let core = data.skinCore else { return }
        surface = view
        worker = core
        profile.load(tuning.display.profile,audio:info.audio,version:theme.id,core:core,view:view)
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

    private func cancelClip(resume: Bool) {
        guard intro != nil else { return }
        intro?.cancel()
        intro = nil
        readyImage = nil
        let finish = onFinish
        onFinish = nil
        endPosition = nil
        let player = pausedPlayer
        pausedPlayer = nil
        surface?.needsDisplay = true
        if resume, let player, player.rate == 0 {
            if let finish { finish() }
            else { player.playImmediately(atRate:rate) }
        }
    }

    func update(_ player:AVPlayer, at time:Double, enabled:Bool) {
        if time > 0.5 { played = false }
        if let endPosition {
            if player.rate > 0 || abs(time-endPosition) > 0.25 { cancelClip(resume:false) }
            return
        }
        if intro != nil {
            if player.rate > 0 || time > 0.5 || !enabled { cancelClip(resume:!enabled) }
            return
        }
        guard enabled, !played, time < 0.15, player.rate > 0, version >= 6,
              worker != nil, player.currentItem != nil else { return }
        played = true
        rate = player.rate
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
        let manual = !display.gauge.automatic && !display.gauge.mode.isEmpty
        playClip(player,result:manual ? display.result : performance.run?.result ?? display.result)
    }

    private func playClip(_ player: AVPlayer, result: String?) {
        guard let worker, let item = player.currentItem else { return }
        pausedPlayer = player
        intro = Task { [weak self, weak player] in
            guard let self, let player else { return }
            await job?.value
            guard !Task.isCancelled else { return }
            defer { if !Task.isCancelled { cancelClip(resume:player.currentItem === item) } }
            guard let atlas else { return }
            var request: [String:Any] = ["audio":audio,"version":version]
            let duration: Double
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
            var start: Double?
            do {
                while !Task.isCancelled, player.currentItem === item, player.rate == 0 {
                    let elapsed = start.map { CACurrentMediaTime()-$0 } ?? 0
                    if elapsed >= duration { break }
                    request["seconds"] = elapsed
                    let frame = try await worker.request(result == nil ? "sdvx_ready_frame" : "sdvx_end_frame",request)
                    try Task.checkCancellation()
                    if frame["kind"] as? String == "raw" {
                        readyImage = try reader.image(decode(PreviewInfo.self,frame))
                        surface?.needsDisplay = true
                    }
                    if start == nil { start = CACurrentMediaTime() }
                    let next = (floor(elapsed*60)+1)/60
                    let delay = next-(CACurrentMediaTime()-(start ?? 0))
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
        key = ""
        played = false
    }

    func draw(_ ctx:CGContext, field:CGRect, data:ChartTimeline, time:Double, duration:Double,
              tuning:ChartTuning, shift:Double, combo:Bool) {
        guard let hud = atlas else { return }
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
        if combo {
            guard tuning.display.combo, count > 0, let slot = box("count") else { return }
            let elapsed = time-(row?[0] ?? data.chain[count-1])
            let scale = 1+0.06*max(0,1-elapsed/0.085)
            let digits = String(count)
            let w = slot.width*scale,h = slot.height*scale
            var x = slot.minX-w*Double(digits.count)/2
            let near = row.map { $0[1] == 2 } ?? (tuning.display.judgement == "near")
            draw("chain")
            for digit in digits {
                let key = near && hud["alt_\(digit)"] != nil ? "alt_\(digit)" : "digit_\(digit)"
                draw(key,CGRect(x:x,y:slot.midY-h/2,width:w,height:h))
                x += w
            }
            if near && elapsed < 0.24 {
                draw(tuning.display.nearEarly ? "early" : "late",alpha:min(1,(0.24-elapsed)*10))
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
                let w = r.height*(char == "." ? 0.30 : version == 5 && name != "gauge_number" ? 0.875 : 0.64)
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
            if panel == "score_only_ex" { digits(ex,"score_number","score_",8) }
            else if box("score_head") != nil {
                digits(String(score.prefix(4)),"score_head","score_",4)
                digits(String(score.suffix(4)),"score_tail","score_tail_",4)
            } else { digits(score,"score_number","score_",8) }
            digits(String(Int(row?[7] ?? 0)),"score_chain","score_small_",4)
            if panel == "score_ex" { digits(ex,"score_extra","score_small_",5) }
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
        }
        if tuning.display.jacket { draw("jacket") }
    }
}

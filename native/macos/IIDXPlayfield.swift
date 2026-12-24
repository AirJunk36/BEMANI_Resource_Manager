import SwiftUI
import AppKit

struct IIDXCatalog: Decodable {
    struct Choice: Decodable, Identifiable {
        let id: Int
        let label: String
        let still: Bool?
        var title: String { still == true ? label+" · "+tr("静帧") : label }
    }
    let judge, lane, turn: [Choice]?
    struct Theme: Decodable {
        let graph: Bool?
        let slot, label: String
        let version: Int
    }
    let audio, title, artist, difficulty: String
    let chart, level: Int
    let themes: [Theme]

    func theme(_ slot:String) -> Theme? {
        themes.first(where:{ slot.isEmpty || $0.slot == slot })
    }

    @MainActor private static var recent: (key:String, skin:SDVXSkin)?

    @MainActor
    func load(_ style:IIDXStyle, backend:Backend) async throws -> SDVXSkin {
        guard let theme = theme(style.slot) else {
            throw BackendError(message:tr("未找到配套素材"))
        }
        let reply = try await backend.request("iidx_skin",["audio":audio,"slot":theme.slot,
            "judge":style.judge,"turn":style.turn,"lane":style.lane,"graph":style.graph && theme.graph == true])
        let atlas = try decode(SDVXSkin.Atlas.self,reply)
        try Task.checkCancellation()
        if let cached = Self.recent, cached.key == atlas.key { return cached.skin }
        let skin = try await Task.detached(priority:.userInitiated) { try SDVXSkin(atlas) }.value
        try Task.checkCancellation()
        Self.recent = (atlas.key,skin)
        return skin
    }
}

struct IIDXStyle: Hashable {
    var slot = ""
    var judge = 0, lane = 0, turn = 0
    var graph = false
}

struct IIDXTarget: Equatable {
    static let grades = ["MAX","AAA+","AAA","AA+","AA","A+","A"]
    private static let steps = [18,17,16,15,14,13,12]
    static let references = ["jiko","rival_average","alave","loave","danav","ghost"]
    static let labels = ["个人最佳","对手平均","全国平均","地区平均","同段位平均","前作 Ghost"]
    var reference: Bool { Self.references.contains(grade) }
    var manual: Bool { grade == "custom" || (reference && grade != "jiko") }
    var grade: String
    var custom = 0
    func score(_ maximum:Int) -> Int {
        if grade == "%" { return (maximum * min(1000,max(0,custom)) + 999) / 1000 }
        guard let index = Self.grades.firstIndex(of:grade) else { return min(maximum,max(0,custom)) }
        return (maximum*Self.steps[index]+17)/18
    }

    func caption(_ maximum:Int) -> String {
        if grade == "MAX" { return "DJ 100%" }
        if grade == "%" {
            let tenths = min(1000,max(0,custom))
            let fraction = tenths%10 == 0 ? "" : ".\(tenths%10)"
            return "DJ \(tenths/10)\(fraction)%"
        }
        if let i = Self.references.firstIndex(of:grade) { return tr(Self.labels[i]) }
        if grade != "custom" { return "LV "+grade }
        return String(format:"DJ %.1f%%",locale:Locale(identifier:"en_US_POSIX"),
                      Double(score(maximum))*100/Double(max(1,maximum)))
    }
}

struct IIDXOptions: View {
    let catalog: IIDXCatalog
    let maximum: Int
    @Binding var tuning: ChartTuning

    private func picker(_ name:String, _ choices:[IIDXCatalog.Choice], _ selection:Binding<Int>) -> some View {
        HStack {
            Text(tr(name))
            Menu {
                if choices.count > 32 {
                    ForEach(Array(stride(from:0,to:choices.count,by:25)), id:\.self) { start in
                        let group = choices[start..<min(start+25,choices.count)]
                        Menu("\(group.first!.id) – \(group.last!.id)") {
                            rows(group,selection)
                        }
                    }
                } else {
                    rows(choices[...],selection)
                }
            } label: {
                Text(verbatim:choices.first { $0.id == selection.wrappedValue }?.title ?? tr("版本默认"))
                    .lineLimit(1).truncationMode(.middle)
            }
            .disabled(choices.count < 2)
        }
    }

    private func rows(_ choices:ArraySlice<IIDXCatalog.Choice>, _ selection:Binding<Int>) -> some View {
        ForEach(choices) { option in
            Button { selection.wrappedValue = option.id } label: {
                if selection.wrappedValue == option.id {
                    Label(option.title,systemImage:"checkmark")
                } else { Text(verbatim:option.title) }
            }
        }
    }

    private func scoreInput(_ entry:Binding<IIDXTarget>) -> some View {
        let percent = entry.wrappedValue.grade == "%"
        let factor = percent ? 10.0 : 1.0
        let limit = percent ? 1000 : maximum
        return ScoreInput(value:Binding(get:{ Double(min(limit,entry.custom.wrappedValue))/factor },
            set:{ entry.custom.wrappedValue = Int(min(Double(limit),max(0,($0*factor).rounded()))) }),
            places:percent ? 1 : 0)
            .frame(width:58,height:22)
    }

    @State private var savedTargets: [String:Int] = [:]

    private func targets(_ extended: Bool) -> some View {
        let entry = $tuning.iidxSecond
        let selection = Binding(get:{ entry.grade.wrappedValue }, set:{ (key:String) in
            let old = entry.wrappedValue
            if old.manual || old.grade == "%" { savedTargets[old.grade] = old.custom }
            entry.wrappedValue = IIDXTarget(grade:key,custom:savedTargets[key] ?? (key == "%" ? 850 : 0))
        })
        return VStack(spacing:6) {
            HStack {
                Text(tr("个人最佳"))
                Spacer()
                Text("EX")
                scoreInput($tuning.iidxFirst)
            }
            HStack(spacing:6) {
                Picker(tr("目标分数"),selection:selection) {
                    ForEach(IIDXTarget.grades,id:\.self) { Text(verbatim:$0).tag($0) }
                    Text(tr("自定义 EX")).tag("custom")
                    if extended {
                        Text(verbatim:"DJ %").tag("%")
                        ForEach(IIDXTarget.references.indices,id:\.self) { i in
                            Text(tr(IIDXTarget.labels[i])).tag(IIDXTarget.references[i])
                        }
                    }
                }.pickerStyle(.menu)
                let goal = tuning.iidxSecond
                if goal.manual || goal.grade == "%" {
                    if goal.reference { Text("EX") }
                    scoreInput(entry)
                } else {
                    let score = goal.grade == "jiko" ? tuning.iidxFirst : goal
                    Text("EX \(score.score(maximum))").monospacedDigit().foregroundStyle(.secondary)
                }
            }
        }
    }

    var body: some View {
        VStack(alignment:.leading,spacing:7) {
            IIDXThemePicker(catalog:catalog,slot:$tuning.iidxStyle.slot)
            if tuning.iidxStyle.slot != "off" {
                HStack {
                    if let list = catalog.judge, !list.isEmpty {
                        picker("判定文字",list,$tuning.iidxStyle.judge)
                    }
                    if let list = catalog.turn, !list.isEmpty {
                        picker("盘面",list,$tuning.iidxStyle.turn)
                    }
                }
                if let list = catalog.lane, !list.isEmpty {
                    picker("挡板",list,$tuning.iidxStyle.lane)
                        .help("SUDDEN+ / HIDDEN+")
                }
                if catalog.theme(tuning.iidxStyle.slot)?.graph == true {
                    Toggle(tr("柱状图"),isOn:$tuning.iidxStyle.graph)
                    if tuning.iidxStyle.graph {
                        let dp = tuning.side == .both
                        if dp || (catalog.theme(tuning.iidxStyle.slot)?.version ?? 0) >= 20 {
                            Picker(tr("柱状图位置"),selection:$tuning.iidxGraphInside) {
                                Text(tr(dp ? "右侧" : "外侧")).tag(false)
                                Text(tr(dp ? "左侧" : "内侧")).tag(true)
                            }.pickerStyle(.segmented)
                        }
                        targets((catalog.theme(tuning.iidxStyle.slot)?.version ?? 0) >= 20)
                    }
                }
            }
        }
    }

    private struct ScoreInput: NSViewRepresentable {
        var value: Binding<Double>
        var places: Int
        func makeNSView(context: Context) -> ChartNumberInput { ChartNumberInput() }
        func updateNSView(_ input: ChartNumberInput, context: Context) { input.configure(value,places:places) }
    }
}

struct IIDXThemePicker: View {
    let catalog: IIDXCatalog
    @Binding var slot: String
    var body: some View {
        Picker(tr("游戏界面"),selection:$slot) {
            if let first = catalog.themes.first {
                Text(verbatim:tr("自动匹配")+" · "+first.label).tag("")
            }
            ForEach(catalog.themes.dropFirst(),id:\.slot) { Text(verbatim:$0.label).tag($0.slot) }
            Text(tr("关闭显示")).tag("off")
        }
        .pickerStyle(.menu)
    }
}

// Layout is in the AFP stage's coordinates, independent of the preview or export size.
@MainActor
final class IIDXPlayfield {
    let skin: SDVXSkin
    let data: ChartTimeline
    private let hits: [Double]
    private let times: [Int:[Double]]
    private let minBPM, maxBPM: Int
    private var keySide: ChartTuning.Side?
    private var keys = [(CGRect,String)]()

    static func side(_ tuning:ChartTuning) -> String { tuning.side.rawValue.lowercased() }

    private var slideStart = 0.0
    private var slideGoal:Bool?
    private var slideOrigin = 0.0
    var sliding = false

    func moveGraph(_ inside:Bool, animated:Bool) {
        guard slideGoal != inside else { return }
        let now = CACurrentMediaTime()
        slideOrigin = animated && slideGoal != nil ? progress(now) : (inside ? 1 : 0)
        slideGoal = inside
        slideStart = now
        sliding = slideOrigin != (inside ? 1 : 0)
    }

    private func progress(_ now:Double) -> Double {
        let forward = slideGoal == true
        let t = min(1,max(0,slideOrigin+(now-slideStart)*(forward ? 2 : -2)))
        sliding = forward ? t < 1 : t > 0
        return t
    }

    private static func movieKeys(_ side:String,_ right:Bool) -> [String] {
        if side != "dp" { return ["movie_"+side] }
        return right ? ["movie_right_dp","movie_right_1_dp"] : ["movie_dp","movie_1_dp","movie_2_dp","movie_3_dp"]
    }

    static func movieRects(_ skin:SDVXSkin, _ tuning:ChartTuning) -> [[Double]] {
        let mode = side(tuning), inside = tuning.iidxGraphInside && tuning.iidxStyle.graph
        let right = inside && skin.layout["movie_right_dp"] != nil
        let dx = inside ? skin.layout["graph_motion_"+mode]?[2] ?? 0 : 0
        return movieKeys(mode,right).compactMap { key in
            guard var v = skin.layout[key], v.count == 4 else { return nil }
            v[0] += dx
            return v
        }
    }

    static func available(_ skin:SDVXSkin, _ tuning:ChartTuning) -> Bool {
        let suffix = side(tuning)
        return skin["frame_"+suffix] != nil && skin.layout["movie_"+suffix]?.count == 4
    }

    init(_ skin:SDVXSkin, _ data:ChartTimeline) {
        self.skin = skin
        self.data = data
        var hits = [Double](), times = [Int:[Double]]()
        for note in data.notes.events {
            hits.append(note[0])
            if note[1] > note[0] { hits.append(note[1]) }
            let lane = Int(note[2])
            if lane == 0 || lane == 15 { times[lane,default:[]].append(note[0]) }
        }
        self.hits = hits.sorted()
        self.times = times
        let bpms = data.clock.map { Int($0[2].rounded()) }
        minBPM = bpms.min() ?? 0
        maxBPM = bpms.max() ?? 0
    }

    private func box(_ name:String) -> CGRect? {
        guard let v = skin.layout[name], v.count == 4, v[2] > 0, v[3] > 0 else { return nil }
        return CGRect(x:v[0],y:v[1],width:v[2],height:v[3])
    }

    private func image(_ ctx:CGContext, _ cg:CGImage, _ rect:CGRect, _ opacity:Double = 1) {
        ctx.saveGState()
        ctx.setAlpha(opacity)
        ctx.translateBy(x:rect.minX,y:rect.maxY)
        ctx.scaleBy(x:1,y:-1)
        ctx.draw(cg,in:CGRect(origin:.zero,size:rect.size))
        ctx.restoreGState()
    }

    private func text(_ value:String, _ rect:CGRect, color:NSColor = .white) {
        guard !value.isEmpty else { return }
        let font = NSFont.systemFont(ofSize:rect.height*0.88,weight:.bold)
        let label = NSAttributedString(string:value,attributes:[.font:font,.foregroundColor:color])
        let size = label.size()
        let scale = min(1,rect.width/max(1,size.width))
        let ctx = NSGraphicsContext.current!.cgContext
        ctx.saveGState()
        ctx.translateBy(x:rect.midX,y:rect.midY)
        ctx.scaleBy(x:scale,y:1)
        label.draw(at:CGPoint(x:-size.width/2,y:-size.height/2))
        ctx.restoreGState()
    }

    private func digits(_ ctx:CGContext, _ key:String, _ value:String, _ rect:CGRect, _ suffix:String = "") {
        let sprites = value.compactMap { skin[key+"_"+($0 == "." ? "dot" : String($0))+suffix] }
        guard sprites.count == value.count, let height = sprites.map(\.height).max(), height > 0 else {
            text(value,rect)
            return
        }
        let sy = rect.height / CGFloat(height)
        let width = CGFloat(sprites.reduce(0){ $0+$1.width })
        let sx = min(sy, rect.width/max(1,width))
        var x = rect.midX-width*sx/2
        for sprite in sprites {
            let w = CGFloat(sprite.width)*sx, h = CGFloat(sprite.height)*sy
            image(ctx,sprite,CGRect(x:x,y:rect.maxY-h,width:w,height:h))
            x += w
        }
    }

    func draw(_ ctx:CGContext, _ bounds:CGRect, time:Double, duration:Double, tuning:ChartTuning,
              columns:[Int], slots:[Int], picture:NSImage?) {
        guard let info = data.iidx else { return }
        let mode = Self.side(tuning)
        let area = CGRect(x:0,y:0,width:1920,height:1080)
        let scale = min(bounds.width/area.width,bounds.height/area.height)
        ctx.saveGState()
        defer { ctx.restoreGState() }
        ctx.translateBy(x:bounds.midX-area.midX*scale,y:bounds.midY-area.midY*scale)
        ctx.scaleBy(x:scale,y:scale)
        ctx.clip(to:area)
        ctx.interpolationQuality = .medium
        let inside = tuning.iidxStyle.graph && tuning.iidxGraphInside
        let right = mode == "dp" && inside && box("movie_right_dp") != nil
        let motion = skin.layout["graph_motion_"+mode]
        let slide = slideGoal == nil ? (inside ? 1.0 : 0.0) : sin(progress(CACurrentMediaTime()) * .pi/2)
        let dx = (motion?[2] ?? 0)*slide
        func field(_ name:String) -> CGRect? {
            if right, let value = box(name+"_dp_right") { return value }
            guard let rect = box(name+"_"+mode) else { return nil }
            if let m = motion, rect.midX >= m[0], rect.midX < m[0]+m[1] {
                return rect.offsetBy(dx:dx,dy:0)
            }
            return rect
        }
        if let frame = (right ? skin["frame_dp_right"] : nil) ?? skin["frame_"+mode] {
            image(ctx,frame,area)
        }
        if let m = motion, let center = skin["center_"+mode] {
            image(ctx,center,CGRect(x:m[0]+dx,y:0,width:m[1],height:1080))
        }
        if let picture, picture.size.width > 0, picture.size.height > 0 {
            for key in Self.movieKeys(mode,right) {
                guard let movie = box(key)?.offsetBy(dx:dx,dy:0) else { continue }
                let sx = movie.width/picture.size.width, sy = movie.height/picture.size.height
                let factor = mode == "dp" && movie.height > movie.width ? max(sx,sy) : min(sx,sy)
                let w = picture.size.width*factor, h = picture.size.height*factor
                ctx.saveGState()
                ctx.clip(to:movie)
                picture.draw(in:CGRect(x:movie.midX-w/2,y:movie.midY-h/2,width:w,height:h),
                             from:.zero,operation:.sourceOver,fraction:1,respectFlipped:true,hints:nil)
                ctx.restoreGState()
            }
        }
        let combo = lowerBound(hits.count) { hits[$0] > time }
        let gauge = min(100,22+2*(78*combo/max(1,hits.count)))
        let bpm = Int(data.segment(at:time)[2].rounded())
        let speed = tuning.speed(data)
        let classic = skin.layout["judge_1p_1"] != nil
        if let r = field("title") { text(info.title,r) }
        if let r = field("artist") { text(info.artist,r) }
        if let r = field("difficulty_"+info.difficulty) ?? field("difficulty") {
            if let label = skin[info.difficulty+(mode == "dp" ? "_dp" : "")] ?? skin[info.difficulty] {
                image(ctx,label,r)
            } else { text(info.difficulty.uppercased(),r) }
        }
        if let rect = field("level_prefix"), let prefix = skin["level_prefix"] { image(ctx,prefix,rect) }
        if let r = field("level"), info.level > 0 {
            if let label = skin["level_\(info.level)"] { image(ctx,label,r) }
            else { text(String(info.level),r) }
        }
        if let r = field("score") { digits(ctx,"score",String(format:"%04d",2*combo),r) }
        if let r = field("maxcombo") { digits(ctx,"score",String(format:"%04d",combo),r) }
        if let r = field("speed") { digits(ctx,"speed",String(format:"%.2f",speed),r) }
        if let r = field("bpm") {
            digits(ctx,"bpm",String(bpm),r)
            if minBPM != maxBPM && !classic {
                let small = CGRect(x:r.minX-64,y:r.midY-8,width:55,height:16)
                digits(ctx,"bpm",String(minBPM),small)
                digits(ctx,"bpm",String(maxBPM),small.offsetBy(dx:r.width+73,dy:0))
            }
        }
        if tuning.iidxStyle.graph, let panel = box("graph_"+mode) {
            ctx.saveGState()
            ctx.translateBy(x:right ? -panel.minX : (motion?[3] ?? 0)*slide,y:0)
            drawGraph(ctx,panel:panel,combo:combo,tuning:tuning)
            ctx.restoreGState()
        }
        if let r = field("percent") {
            if field("percent_0") != nil {
                let prefix = mode == "dp" && skin["percent_dp_0"] != nil ? "percent_dp_" : "percent_"
                var number = gauge
                for index in (0...2).reversed() {
                    if number == 0 && index < 2 { break }
                    if let cell = field("percent_\(index)") {
                        let digit = String(number % 10)
                        if let glyph = skin[prefix+digit] { image(ctx,glyph,cell) }
                        else { text(digit,cell) }
                    }
                    number /= 10
                }
            } else {
                digits(ctx,"percent",String(gauge),r)
            }
        }
        if let r = field("gauge") {
            let right = mode == "2p"
            let w = r.width*CGFloat(gauge)/100
            ctx.saveGState()
            ctx.clip(to:CGRect(x:right ? r.maxX-w : r.minX,y:r.minY,width:w,height:r.height))
            if let bar = skin[right ? "gauge_2p" : "gauge_1p"] { image(ctx,bar,r) }
            else {
                for i in 0..<50 {
                    ctx.setFillColor((i<39 ? NSColor.systemBlue : .systemRed).cgColor)
                    ctx.fill(CGRect(x:r.minX+CGFloat(right ? 49-i : i)*r.width/50,y:r.minY,width:r.width/50-1,height:r.height))
                }
            }
            ctx.restoreGState()
        }
        let dual = columns.count == 16
        let beat = data.beat(at:time), span = (174000.0/36000)/speed
        let end = data.seconds(atBeat:beat+span)
        let notes = data.notes.visible(from:time-(classic ? 0.5 : 0.24),to:max(time,end))
        if keySide != tuning.side { keys.removeAll(keepingCapacity:true); keySide = tuning.side }
        for group in 0..<(dual ? 2 : 1) {
            let side = dual ? (group == 0 ? "dp_l" : "dp_r") : mode
            let left = dual ? group == 0 : mode == "1p"
            let origin = group*8
            let r = box("lane_"+side) ?? CGRect(x:dual ? (left ? 455 : 1025) : (left ? 71 : 1409),y:0,width:440,height:728)
            if keys.count == origin {
                var x = r.midX-216
                for i in 0..<8 {
                    let key = i-(left ? 1 : 0)
                    let turn = key < 0 || key == 7
                    let w:CGFloat = turn ? 90 : (key%2 == 0 ? 52 : 40)
                    if !left && turn { x += 14 }
                    keys.append((CGRect(x:x,y:r.minY,width:w,height:r.height),turn ? "turn" : key%2 == 0 ? "white" : "black"))
                    x += w + (left && turn ? 14 : 0)
                }
            }
            if let track = box("progress_"+side), let marker = skin["marker"] {
                let h = track.width * CGFloat(marker.height)/CGFloat(marker.width)
                let progress = min(1,max(0,time/max(0.01,duration)))
                let offset = (track.height-h)*progress
                image(ctx,marker,CGRect(x:track.minX,y:track.minY+offset,width:track.width,height:h))
            }
            let scratch = columns[origin+(left ? 0 : 7)]
            if let turn = box("turn_"+side), let disc = skin["turn"] {
                let events = times[scratch] ?? []
                let index = lowerBound(events.count) { events[$0] > time }
                let bonus = index > 0 ? max(0,1-(time-events[index-1])*4) : 0
                ctx.saveGState()
                ctx.translateBy(x:turn.midX,y:turn.midY)
                ctx.rotate(by:time*3.49+Double(index)-bonus)
                image(ctx,disc,CGRect(x:-turn.width/2,y:-turn.height/2,width:turn.width,height:turn.height))
                ctx.restoreGState()
            }
            drawLane(ctx,r,side:side,origin:origin,time:time,beat:beat,span:span,end:end,tuning:tuning,slots:slots,notes:notes,combo:combo)
        }
    }

    private var caption: (target:IIDXTarget, text:String, glyphs:[CGImage], width:CGFloat)?

    private func targetCaption(_ ctx:CGContext, _ target:IIDXTarget, _ maximum:Int, _ rect:CGRect) {
        if caption?.target != target {
            let title = target.caption(maximum)
            let letters = title.utf8.compactMap { skin["graph_char_"+String($0)] }
            caption = (target,title,letters,CGFloat(letters.reduce(0) { $0+$1.width }))
        }
        guard let caption else { return }
        guard let first = caption.glyphs.first, caption.glyphs.count == caption.text.utf8.count else {
            text(caption.text,rect)
            return
        }
        let scale = min(rect.width/caption.width,rect.height/CGFloat(first.height))
        let height = CGFloat(first.height)*scale
        var x = rect.midX-caption.width*scale/2
        for glyph in caption.glyphs {
            let width = CGFloat(glyph.width)*scale
            image(ctx,glyph,CGRect(x:x,y:rect.midY-height/2,width:width,height:height))
            x += width
        }
    }

    private func drawGraph(_ ctx:CGContext, panel:CGRect, combo:Int, tuning:ChartTuning) {
        let side = Self.side(tuning)
        guard let backdrop = skin["graph_panel_"+side] ?? skin["graph_panel"] else { return }
        image(ctx,backdrop,panel)
        let total = max(1,data.maximumEX), current = 2*combo
        let targets = [tuning.iidxFirst,tuning.iidxSecond]
        func field(_ key:String) -> CGRect? { box("graph_"+key+"_"+side) }
        func number(_ value:Int, _ key:String, header:Bool = false) {
            guard let rect = field(key) else { return }
            let step = rect.width/4
            var remaining = min(9999,value)
            for i in (0..<4).reversed() {
                let leading = remaining == 0 && i < 3
                if leading && !header { break }
                let n = String(remaining%10)
                let slot = CGRect(x:rect.minX+CGFloat(i)*step,y:rect.minY,width:step,height:rect.height)
                if let glyph = skin["graph_digit_"+n] {
                    let w = min(step,CGFloat(glyph.width)*rect.height/CGFloat(glyph.height))
                    image(ctx,glyph,slot.insetBy(dx:(step-w)/2,dy:0),leading ? 0.5 : 1)
                } else { text(n,slot) }
                remaining /= 10
            }
        }
        let goal = targets[1]
        let own = goal.grade == "jiko"
        if let rect = field("heading"),
           let title = skin["graph_heading_"+goal.grade] ?? skin["graph_heading_pacemaker"] {
            image(ctx,title,rect)
        }
        number(current,"score",header:true)
        number(targets[own ? 0 : 1].score(total),"pace",header:true)
        let count = own ? 2 : 3
        for i in 0..<count {
            let value = i == 0 ? current : targets[i-1].score(total)
            let atTime = i == 0 ? Double(current) : Double(current*value)/Double(total)
            if let bar = field("bar_\(i)"), let texture = skin["graph_\(i)"] {
                func fill(_ score:Double, opacity:Double) {
                    let h = bar.height*min(1,score/Double(total))
                    guard h > 0 else { return }
                    ctx.saveGState()
                    ctx.clip(to:CGRect(x:bar.minX,y:bar.maxY-h,width:bar.width,height:h))
                    image(ctx,texture,bar,opacity)
                    ctx.restoreGState()
                }
                if i != 0 { fill(Double(value),opacity:0.24) }
                fill(atTime,opacity:1)
            }
            if let rect = field("label_\(i)") {
                if i == 2 {
                    let tag = field("tag") ?? rect
                    let bg = goal.grade == "ghost" ? skin["graph_tag_ghost"] : nil
                    if let background = bg ?? skin["graph_tag"] { image(ctx,background,tag) }
                    if goal.reference, let title = skin["graph_text_"+goal.grade] {
                        image(ctx,title,tag)
                    } else { targetCaption(ctx,goal,total,rect) }
                } else if let tag = skin[i == 0 ? "graph_text_you" : "graph_text_mybest"] {
                    image(ctx,tag,rect)
                } else {
                    text(i == 0 ? "YOU" : "MY BEST",rect)
                }
            }
            number(value,"value_\(i)")
        }
        // The score differences overlay the bars, independently of the tags.
        for i in 1..<count {
            guard let rect = field("delta_\(i)") else { continue }
            let key = "graph_caption_\(i)"
            if let tag = skin[key], let position = field("caption_\(i)") {
                image(ctx,tag,position)
            }
            let pace = targets[i-1].score(total)
            let difference = current - (current*pace+total-1)/total
            let prefix = difference < 0 ? "graph_minus" : "graph_plus"
            let str = String(format:field("fixed") == nil ? "%+d" : "%+05d",difference)
            let step = rect.width/5
            if skin[prefix+"_0"] == nil {
                text(str,rect)
                continue
            }
            for (index,ch) in str.reversed().enumerated() {
                if let glyph = skin[prefix+"_"+String(ch)] {
                    let width = min(step,rect.height*CGFloat(glyph.width)/CGFloat(glyph.height))
                    image(ctx,glyph,CGRect(x:rect.maxX-CGFloat(index+1)*step,y:rect.minY,width:width,height:rect.height))
                }
            }
        }
    }

    // The combo glyph includes transparent space. Its advance is smaller than
    // the texture width, and the complete group is centred before scaling.
    private func drawGreat(_ ctx:CGContext, side:String, combo:Int, age:Double, lane:CGRect, lift:Double) {
        let value = String(min(99999,combo))
        let classic = skin.layout["judge_\(side)_\(value.count)"].flatMap { $0.count == 4 ? $0 : nil }
        guard age < (classic == nil ? 0.23 : 0.5) else { return }
        let frame = Int(age*60)
        let phase = classic == nil ? frame%3 : [0,2,1][(30-frame)%6/2]
        guard let judge = skin["judge_"+["white","blue","pink"][phase]] else {
            text("GREAT  "+value,CGRect(x:lane.midX-174,y:lane.maxY-lift-194,width:348,height:48),color:.cyan)
            return
        }
        let suffix = ["g","b","r"][phase]
        let hd = judge.height >= 90
        let scale:CGFloat = classic != nil ? 3 : hd ? 1 : 1.5
        let heightScale:CGFloat = classic != nil ? 2.25 : scale
        let pitch:CGFloat = hd ? 55 : 37
        let overlap:CGFloat = hd ? 16 : 11
        let center:CGFloat
        switch lane.midX {
        case ..<470: center = hd ? 293 : 292.5
        case 470..<960: center = 675
        case 960..<1440: center = 1245
        default: center = hd ? 1627 : 1627.5
        }
        let width:CGFloat = hd ? 250 : 170
        let x = classic?[0] ?? (center - (floor((width+pitch*CGFloat(value.count)-overlap)/2)+overlap)*scale)
        let y = (classic?[1] ?? (hd ? 515.0 : 513.0))-lift
        let first = classic?[2] ?? x+(width-overlap)*scale
        let step = classic?[3] ?? pitch*scale
        image(ctx,judge,CGRect(x:x,y:y,width:CGFloat(judge.width)*scale,height:CGFloat(judge.height)*heightScale))
        for (i,d) in value.enumerated() {
            guard let glyph = skin["combo_\(d)"+suffix] else { continue }
            let left = first+CGFloat(i)*step
            image(ctx,glyph,CGRect(x:left,y:y,width:CGFloat(glyph.width)*scale,height:CGFloat(glyph.height)*heightScale))
        }
    }

    private func drawLane(_ ctx:CGContext, _ r:CGRect, side:String, origin:Int, time:Double, beat:Double, span:Double, end:Double,
                          tuning:ChartTuning, slots:[Int], notes:ArraySlice<[Double]>, combo:Int) {
        let lane = CGRect(x:r.midX-216,y:r.minY,width:432,height:r.height)
        let line = lane.maxY-lane.height*CGFloat(tuning.lift)/1000
        let top = lane.minY+lane.height*CGFloat(tuning.top)/1000
        let bottom = line-lane.height*CGFloat(tuning.bottom)/1000
        let pixels = lane.height/span
        func y(_ t:Double) -> Double { line-(data.beat(at:t)-beat)*pixels }
        func bar(_ name:String,_ rect:CGRect,_ color:NSColor) {
            if let texture = skin[name] { image(ctx,texture,rect) }
            else { ctx.setFillColor(color.cgColor); ctx.fill(rect) }
        }
        ctx.saveGState()
        ctx.clip(to:lane)
        let first = lowerBound(data.bars.count) { data.bars[$0] >= time }
        for mark in data.bars[first...] {
            if mark > end { break }
            bar("line",CGRect(x:lane.minX,y:y(mark)-1,width:432,height:2),.gray)
        }
        var flashes = [(Double,CGFloat)]()
        var recent = 1.0
        for note in notes {
            let slot = slots[Int(note[2])]
            guard slot >= origin && slot < origin+8 else { continue }
            let (k,type) = keys[slot]
            let held = note[0] <= time && note[1] > time
            let age = time-(note[1] <= time ? note[1] : note[0])
            let tint = type == "turn" ? NSColor.systemRed : type == "black" ? NSColor.systemBlue : .white
            if age >= 0 { recent = min(recent,age) }
            if age >= 0 && (age < 0.23 || held) {
                let light = held ? 0.76 : max(0,1-age/0.14)
                if light > 0, let beam = skin["beam_"+type] {
                    image(ctx,beam,CGRect(x:k.minX,y:top,width:k.width,height:line-top),light)
                }
                flashes.append((held ? age.truncatingRemainder(dividingBy:0.18) : age,k.midX))
            }
            guard note[1] > time else { continue }
            let start = min(line,y(note[0]))
            if note[1] > note[0] {
                let finish = max(top-24,y(note[1]))
                let prefix = "hold_"+type+"_"
                if start > finish {
                    let body = CGRect(x:k.minX,y:finish,width:k.width,height:start-finish)
                    bar(prefix+(held ? "beam1" : "beam0"),body,tint.withAlphaComponent(0.5))
                }
                if finish > top-24 {
                    bar(prefix+"end",CGRect(x:k.minX,y:finish-12,width:k.width,height:24),tint)
                }
                bar(prefix+"start",CGRect(x:k.minX,y:start-24,width:k.width,height:24),tint)
            } else {
                bar("note_"+type,CGRect(x:k.minX,y:start-15,width:k.width,height:15),tint)
            }
        }
        ctx.setFillColor(ChartCanvas.background.cgColor)
        if top > lane.minY {
            ctx.fill(CGRect(x:lane.minX,y:lane.minY,width:432,height:top-lane.minY))
            if let cover = skin["cover"] { image(ctx,cover,lane.offsetBy(dx:0,dy:top-lane.maxY)) }
        }
        if bottom < lane.maxY {
            ctx.fill(CGRect(x:lane.minX,y:bottom,width:432,height:lane.maxY-bottom))
            if tuning.bottom > 0, let cover = skin["cover"] {
                ctx.saveGState()
                ctx.clip(to:CGRect(x:lane.minX,y:bottom,width:lane.width,height:line-bottom))
                image(ctx,cover,lane.offsetBy(dx:0,dy:bottom-lane.minY))
                ctx.restoreGState()
            }
        }
        bar("red_line",CGRect(x:lane.minX,y:line-7,width:432,height:7),.red)
        ctx.restoreGState()
        ctx.saveGState()
        ctx.setBlendMode(.plusLighter)
        for (age,x) in flashes {
            if let spark = skin["exp_\(min(8,Int(age*40)))"] {
                image(ctx,spark,CGRect(x:x-85,y:line-80,width:170,height:154),0.8)
            }
        }
        ctx.restoreGState()
        if combo > 0 && recent < 0.5 {
            drawGreat(ctx,side:side,combo:combo,age:recent,lane:lane,lift:lane.maxY-line)
        }
    }
}

import SwiftUI
import Combine

enum ChartLaserColor: Int, CaseIterable {
    case blue, red, green, yellow
    var name: String {
        switch self {
        case .blue: return tr("蓝色")
        case .red: return tr("红色")
        case .green: return tr("绿色")
        case .yellow: return tr("黄色")
        }
    }
    var tint: NSColor { Self.palette[rawValue] }
    static let rgb = [0x05ceff,0xff239f,0x58e737,0xffcd21]
    private static let palette = rgb.map { rgb in
        NSColor(srgbRed:Double(rgb >> 16)/255,green:Double((rgb >> 8) & 255)/255,blue:Double(rgb & 255)/255,alpha:1)
    }
    static let standard: [Self] = [.blue,.red]
}

// Keep saved values in portrait coordinates. Only the controls are relative
// to the calibrated camera, so changing the units never moves an existing lane.
struct SDVXTrackScale {
    static let length = Self(base:35.17,limits:(35.17*0.8)...67)
    static let position = Self(base:70.31,limits:(70.31*0.9)...83)
    let base: Double
    let limits: ClosedRange<Double>
    var range: ClosedRange<Double> { percent(limits.lowerBound)...percent(limits.upperBound) }
    func percent(_ value: Double) -> Double { (value/base*10000).rounded()/100 }
    func stored(_ percent: Double) -> Double {
        let p = (percent*100).rounded()/100
        if p <= range.lowerBound { return limits.lowerBound }
        if p >= range.upperBound { return limits.upperBound }
        return base*(p/100)
    }
    static func snapped(_ percent: Double) -> Double { abs(percent-100) <= 1 ? 100 : percent }
}

// A green number is 600 units per second. Changing tempo moves the highway,
// never the media clock. Only an explicit re-lock changes the reference BPM.
struct ChartTuning: Equatable {
    var iidxStyle = IIDXStyle()
    var iidxGraphInside = false
    var iidxFirst = IIDXTarget(grade:"custom")
    var iidxSecond = IIDXTarget(grade:"AAA")
    struct Display: Codable, Equatable {
        var judgement = "critical"
        var nearEarly = true
        var combo = true, information = true, jacket = true, speed = true, ready = false
        var track = 0
        var gauge = SDVXGauge()
        var random = SDVXRandom()
        var score = "score_ex"
        var profile = SDVXProfile()
        // Optional storage keeps the earlier saved display settings readable.
        private var showEnding, hudEnabled, judgeEnabled, railEnabled, immersiveHUD: Bool?
        var showRail: Bool {
            get { railEnabled ?? true }
            set { railEnabled = newValue }
        }
        var immersive: Bool {
            get { immersiveHUD ?? false }
            set { immersiveHUD = newValue }
        }
        private var judgeSlot, timingRange, offsetRange: Int?
        private var reverseTiming, bpmPreview: Bool?
        var timing: Int {
            get { timingRange ?? 1 }
            set { timingRange = newValue }
        }
        var milliseconds: Int {
            get { offsetRange ?? 1 }
            set { offsetRange = newValue }
        }
        var invertTiming: Bool {
            get { reverseTiming ?? false }
            set { reverseTiming = newValue }
        }
        var showNextBPM: Bool {
            get { bpmPreview ?? true }
            set { bpmPreview = newValue }
        }
        var hud: Bool {
            get { hudEnabled ?? true }
            set { hudEnabled = newValue }
        }
        var showJudgement: Bool {
            get { judgeEnabled ?? true }
            set { judgeEnabled = newValue }
        }
        var judgementPosition: Int {
            get { min(5,max(1,judgeSlot ?? 3)) }
            set { judgeSlot = newValue }
        }
        var ending: Bool {
            get { showEnding ?? false }
            set { showEnding = newValue }
        }
        var result: String {
            if !gauge.automatic && !gauge.mode.isEmpty {
                let passed = gauge.mode == "effective" ? gauge.percent >= 70 : gauge.percent > 0
                return passed ? "complete" : "crash"
            }
            switch judgement {
            case "near": return "ultimate"
            case "scritical": return "perfect_s"
            default: return "perfect"
            }
        }
    }
    var display = Display()
    enum Mode: String, CaseIterable { case normal = "NHS", floating = "FHS", classic = "CLASSIC", lane = "LANE SPEED", direct = "HI-SPEED" }
    enum Side: String { case left = "1P", right = "2P", both = "DP" }
    enum Cover: String, CaseIterable { case top = "SUDDEN+", bottom = "HIDDEN+", lift = "LIFT" }
    var mode: Mode = .floating
    var side: Side = .left
    var normalLevel = 18
    var green = 300.0
    var anchor: Double?
    var manual = 3.0
    var laneSpeed = 6.0
    var trackLength = SDVXTrackScale.length.base, trackPosition = SDVXTrackScale.position.base
    var actorSize = 100.0, actorOffset = 0.0, deckSize = 100.0
    private let allowsCovers: Bool
    private(set) var top = 0, bottom = 0, lift = 0
    var stage = StageSelection()
    var noticeMS = 0
    var laserColors = ChartLaserColor.standard
    var trackMotion = true, chartVisuals = true
    var left = Array(1...7), right = Array(1...7)
    var visible: Double { Double(1000 - top - bottom - lift) / 1000 }

    init(layout: String) {
        allowsCovers = layout != "sdvx"
        if layout == "dp" { side = .both }
        if layout == "sdvx" { mode = .lane; left = Array(1...4) }
    }
    subscript(cover: Cover) -> Int {
        get { switch cover { case .top: return top; case .bottom: return bottom; case .lift: return lift } }
        set {
            let value = min(limit(cover), max(0, newValue))
            switch cover { case .top: top = value; case .bottom: bottom = value; case .lift: lift = value }
        }
    }
    func limit(_ cover: Cover) -> Int { allowsCovers ? 999 - top - bottom - lift + self[cover] : 0 }
    func speed(_ data: ChartTimeline) -> Double {
        switch mode {
        case .normal: return 174000 / (Double(data.normal[normalLevel-1]) * data.reference)
        case .floating: return min(10,max(0.01,174000 * visible / (green * (anchor ?? data.reference))))
        case .lane: return laneSpeed * 100 / data.reference
        case .classic, .direct: return manual
        }
    }
    func readout(_ data: ChartTimeline, bpm: Double) -> Double {
        let product = speed(data) * bpm
        return data.sdvx ? product / 100 : (174000 * visible / product).rounded()
    }
    mutating func setGreen(_ target: Double, bpm: Double) {
        mode = .floating; anchor = bpm; green = min(9999,max(1,target.rounded()))
    }
    mutating func setSpeed(_ multiplier: Double, bpm: Double) {
        let rate = min(mode == .direct ? 8 : 10, max(mode == .direct ? 0.5 : 0.01,multiplier))
        if mode == .floating {
            anchor = bpm
            green = 174000 * visible / (rate * bpm)
        } else { manual = rate }
    }

    // Display order contains source lanes. Scratch and the FX/laser tracks
    // never enter the key permutation.
    func columns(_ layout: String) -> [Int] {
        if layout == "sdvx" { return left.map { $0 - 1 } }
        if layout == "sp" { return side == .right ? left + [0] : [0] + left }
        let p1 = [0] + left, p2 = right.map { $0 + 7 } + [15]
        return side == .both ? p1 + p2 : side == .left ? p1 : p2
    }
}

final class ChartPreferences {
    private var stageSong: String?
    private var iidxSelection: (audio:String,style:IIDXStyle,first:IIDXTarget,second:IIDXTarget,inside:Bool)?
    private func applyIIDX(_ data:ChartTimeline, _ tuning:inout ChartTuning) {
        guard let last = iidxSelection, last.audio == data.iidx?.audio else {
            tuning.iidxStyle = IIDXStyle()
            return
        }
        tuning.iidxStyle = last.style
        tuning.iidxFirst = last.first
        tuning.iidxSecond = last.second
        tuning.iidxGraphInside = last.inside
    }
    private var saved: [String:(ObjectIdentifier,ChartTuning)] = [:]
    subscript(data: ChartTimeline) -> ChartTuning {
        get {
            guard let (id,value) = saved[data.layout] else {
                var tuning = ChartTuning(layout:data.layout)
                applyIIDX(data,&tuning)
                if data.sdvx {
                    let defaults = UserDefaults.standard
                    if let value = defaults.object(forKey:"sdvxTrackLength") as? Double, SDVXTrackScale.length.limits.contains(value) { tuning.trackLength = value }
                    tuning.noticeMS = defaults.integer(forKey:"sdvxNoticeMS")
                    if let value = defaults.data(forKey:"sdvxDisplay"),
                       let state = try? JSONDecoder().decode(ChartTuning.Display.self,from:value) {
                        tuning.display = state
                        if state.score == "score" { tuning.display.score = "score_ex" }
                    }
                    if let v = defaults.object(forKey:"sdvxTrackPosition") as? Double, SDVXTrackScale.position.limits.contains(v) { tuning.trackPosition = v }
                    if let v = defaults.object(forKey:"sdvxActorSize") as? Double, (70...140).contains(v) { tuning.actorSize = v }
                    if let v = defaults.object(forKey:"sdvxActorOffset") as? Double, (-20...20).contains(v) { tuning.actorOffset = v }
                    if let v = defaults.object(forKey:"sdvxDeckSize") as? Double, (80...125).contains(v) { tuning.deckSize = v }
                    tuning.stage.background = defaults.object(forKey:"sdvxSceneBackground") as? Bool ?? true
                    tuning.stage.live2D = defaults.object(forKey:"sdvxSceneLive2D") as? Bool ?? true
                    tuning.stage.nemsys = defaults.object(forKey:"sdvxSceneDeck") as? Bool ?? true
                    tuning.stage.deck = defaults.string(forKey:"sdvxNemsys") ?? ""
                    tuning.stage.validate(data.stage)
                    tuning.trackMotion = UserDefaults.standard.object(forKey:"sdvxTrackMotion") as? Bool ?? true
                    tuning.chartVisuals = UserDefaults.standard.object(forKey:"sdvxChartVisuals") as? Bool ?? true
                }
                if data.sdvx, let ids = UserDefaults.standard.array(forKey:"sdvxLaserColors") as? [Int], ids.count == 2 {
                    let colors = ids.compactMap(ChartLaserColor.init(rawValue:))
                    if colors.count == 2 { tuning.laserColors = colors }
                }
                return tuning
            }
            var tuning = value
            applyIIDX(data,&tuning)
            if id != ObjectIdentifier(data) {
                tuning.anchor = nil
                if data.sdvx {
                    if stageSong != data.stage?.audio { tuning.stage.scene = ""; tuning.stage.actor = "" }
                    tuning.stage.validate(data.stage)
                }
            }
            return tuning
        }
        set {
            let old = self[data]
            if let info = data.iidx { iidxSelection = (info.audio,newValue.iidxStyle,newValue.iidxFirst,newValue.iidxSecond,newValue.iidxGraphInside) }
            if data.sdvx {
                stageSong = data.stage?.audio
                let defaults = UserDefaults.standard
                if newValue.trackLength != old.trackLength { defaults.set(newValue.trackLength,forKey:"sdvxTrackLength") }
                if newValue.display != old.display { defaults.set(try? JSONEncoder().encode(newValue.display),forKey:"sdvxDisplay") }
                if newValue.noticeMS != old.noticeMS { defaults.set(newValue.noticeMS,forKey:"sdvxNoticeMS") }
                if newValue.trackPosition != old.trackPosition { defaults.set(newValue.trackPosition,forKey:"sdvxTrackPosition") }
                if newValue.actorSize != old.actorSize { defaults.set(newValue.actorSize,forKey:"sdvxActorSize") }
                if newValue.actorOffset != old.actorOffset { defaults.set(newValue.actorOffset,forKey:"sdvxActorOffset") }
                if newValue.deckSize != old.deckSize { defaults.set(newValue.deckSize,forKey:"sdvxDeckSize") }
                if newValue.stage.background != old.stage.background { defaults.set(newValue.stage.background,forKey:"sdvxSceneBackground") }
                if newValue.stage.live2D != old.stage.live2D { defaults.set(newValue.stage.live2D,forKey:"sdvxSceneLive2D") }
                if newValue.stage.nemsys != old.stage.nemsys { defaults.set(newValue.stage.nemsys,forKey:"sdvxSceneDeck") }
                if newValue.stage.deck != old.stage.deck { defaults.set(newValue.stage.deck,forKey:"sdvxNemsys") }
            }
            if data.sdvx && newValue.chartVisuals != old.chartVisuals {
                UserDefaults.standard.set(newValue.chartVisuals,forKey:"sdvxChartVisuals")
            }
            if data.sdvx && newValue.trackMotion != old.trackMotion {
                UserDefaults.standard.set(newValue.trackMotion,forKey:"sdvxTrackMotion")
            }
            if data.sdvx && newValue.laserColors != old.laserColors {
                UserDefaults.standard.set(newValue.laserColors.map(\.rawValue),forKey:"sdvxLaserColors")
            }
            saved[data.layout] = (ObjectIdentifier(data),newValue)
        }
    }
}

// Discrete layout changes go through SwiftUI. Continuous adjustments go
// directly to the existing rows, readouts and canvas without relaying out
// the settings popover (or the rest of the workspace) on each drag event.
final class ChartLive: ObservableObject {
    @Published var bpm: Double
    @Published var scroll: Double
    let changes = PassthroughSubject<ChartTuning,Never>()
    var tuning: ChartTuning {
        didSet {
            guard tuning != oldValue else { return }
            if tuning.iidxStyle != oldValue.iidxStyle || tuning.iidxFirst != oldValue.iidxFirst ||
                tuning.iidxSecond != oldValue.iidxSecond || tuning.iidxGraphInside != oldValue.iidxGraphInside ||
                tuning.mode != oldValue.mode || tuning.side != oldValue.side ||
                tuning.left != oldValue.left || tuning.right != oldValue.right ||
                tuning.trackMotion != oldValue.trackMotion || tuning.chartVisuals != oldValue.chartVisuals ||
                tuning.display != oldValue.display || tuning.noticeMS != oldValue.noticeMS || tuning.stage != oldValue.stage || tuning.laserColors != oldValue.laserColors {
                objectWillChange.send()
            }
            changes.send(tuning)
        }
    }
    var binding: Binding<ChartTuning> { Binding(get:{ self.tuning },set:{ self.tuning = $0 }) }
    init(_ bpm: Double, tuning: ChartTuning) { self.bpm = bpm; self.scroll = bpm; self.tuning = tuning }
}

// Keep typed digits separate from the live readout. The player can cross a
// tempo change while the field editor still owns an uncommitted number.
final class ChartNumberInput: NSTextField, NSTextFieldDelegate {
    var value: Binding<Double> = .constant(0)
    var updates: AnyCancellable?
    private var edited = false
    private var places = 0
    private var previous: Double?

    init(green: Bool = false) {
        super.init(frame:.zero)
        bezelStyle = .roundedBezel
        controlSize = .small
        alignment = .right
        font = .monospacedDigitSystemFont(ofSize:12,weight:.medium)
        if green { textColor = .systemGreen }
        delegate = self
        setContentCompressionResistancePriority(.defaultLow,for:.horizontal)
        setContentHuggingPriority(.defaultLow,for:.horizontal)
    }
    required init?(coder: NSCoder) { fatalError() }
    func configure(_ value: Binding<Double>, places: Int) {
        self.value = value
        if self.places != places { self.places = places; previous = nil }
        refresh()
    }
    private func refresh() {
        guard currentEditor() == nil else { return }
        let n = value.wrappedValue
        guard n != previous else { return }
        previous = n
        stringValue = String(format:"%.*f",places,n)
    }
    func controlTextDidBeginEditing(_ obj: Notification) { edited = false }
    func controlTextDidChange(_ obj: Notification) { edited = true }
    func controlTextDidEndEditing(_ obj: Notification) {
        let movement = obj.userInfo?["NSTextMovement"] as? Int
        let raw = stringValue.trimmingCharacters(in:.whitespacesAndNewlines)
            .replacingOccurrences(of:",",with:".")
        if edited, movement != NSTextMovement.cancel.rawValue, let n = Double(raw), n.isFinite {
            value.wrappedValue = n
        }
        previous = nil
        edited = false
        refresh()
    }
}

private struct GreenNumber: NSViewRepresentable {
    let live: ChartLive
    var value: Binding<Double>
    func makeNSView(context: Context) -> ChartNumberInput {
        let input = ChartNumberInput(green:true)
        input.identifier = .init("chart.green")
        input.setAccessibilityLabel(tr("绿字"))
        input.updates = live.changes.sink { [weak input] _ in
            guard let input else { return }
            input.configure(input.value,places:0)
        }
        return input
    }
    func updateNSView(_ input: ChartNumberInput,context: Context) { input.configure(value,places:0) }
}

// Track continuously with one native slider. Tick marks for every hundredth
// of a speed setting are expensive to rebuild while a popover is visible.
struct TuningNumber: NSViewRepresentable {
    let live: ChartLive
    let name: String
    let range: ClosedRange<Double>
    let step: Double
    let value: Binding<Double>
    var cover: ChartTuning.Cover?
    var snapTrack = false

    final class Row: NSView {
        let title = NSTextField(labelWithString:"")
        let slider = NSSlider()
        let number = ChartNumberInput()
        let stepper = NSStepper()
        var snapTrack = false

        override init(frame: NSRect) {
            super.init(frame:frame)
            title.font = .systemFont(ofSize:11,weight:.semibold)
            for child in [title,slider,number,stepper] { addSubview(child) }
            slider.isContinuous = true
            for item in [slider as NSControl,stepper] {
                item.controlSize = .small; item.target = self; item.action = #selector(set(_:))
            }
        }
        required init?(coder: NSCoder) { fatalError() }
        override func layout() {
            super.layout()
            let w = bounds.width, y = bounds.midY
            let inset: CGFloat = w < 275 ? 0 : 94
            title.isHidden = inset == 0
            title.frame = .init(x:0,y:y-8,width:90,height:16)
            slider.frame = .init(x:inset,y:y-10,width:max(1,w-inset-100),height:20)
            number.frame = .init(x:w-91,y:y-11,width:66,height:22)
            stepper.frame = .init(x:w-21,y:y-12,width:19,height:24)
        }
        @objc private func set(_ sender: NSControl) {
            if snapTrack, sender === slider, NSApp.currentEvent?.type != .keyDown {
                slider.doubleValue = SDVXTrackScale.snapped(slider.doubleValue)
            }
            number.value.wrappedValue = sender.doubleValue
        }
    }
    func makeNSView(context: Context) -> Row { Row(frame:.zero) }
    func sizeThatFits(_ proposal: ProposedViewSize,nsView:Row,context:Context) -> CGSize? {
        CGSize(width:proposal.width ?? 368,height:25)
    }
    func updateNSView(_ row: Row,context: Context) {
        row.number.updates = live.changes.sink { [weak row] _ in
            if let row { sync(row) }
        }
        sync(row)
    }
    private func sync(_ row: Row) {
        row.snapTrack = snapTrack
        let range = cover.map { 0...Double(live.tuning.limit($0)) } ?? range
        let slider=row.slider, stepper=row.stepper
        if row.title.stringValue != name {
            row.title.stringValue = name
            slider.identifier = .init("chart.\(name)")
            for item in [row.number,slider,stepper] { item.setAccessibilityLabel(name) }
        }
        if slider.minValue != range.lowerBound || slider.maxValue != range.upperBound {
            slider.minValue = range.lowerBound; slider.maxValue = range.upperBound
            stepper.minValue = range.lowerBound; stepper.maxValue = range.upperBound
            slider.isEnabled = range.upperBound > range.lowerBound
            stepper.isEnabled = slider.isEnabled
        }
        if stepper.increment != step { stepper.increment = step; slider.altIncrementValue = step }
        let n = value.wrappedValue
        if abs(slider.doubleValue-n) > step*0.5 { slider.doubleValue = n }
        if stepper.doubleValue != n { stepper.doubleValue = n }
        row.number.configure(value,places:step == 1 ? 0 : 2)
    }
}

private struct DeckOrder: View {
    let name: String
    @Binding var order: [Int]
    @State private var first: Int?

    var body: some View {
        HStack(spacing:4) {
            if order.count > 4 { Text(name).font(.caption.bold()).frame(width:21,alignment:.leading) }
            ForEach(order.indices,id:\.self) { i in
                Button {
                    if let first { order.swapAt(first,i); self.first = nil }
                    else { first = i }
                } label: {
                    Text(verbatim:order.count == 4 ? ["A","B","C","D"][order[i]-1] : String(order[i]))
                        .monospacedDigit().frame(width:order.count == 4 ? 12 : 17,height:19)
                }.buttonStyle(.borderedProminent)
                 .tint(first == i ? Color.accentColor : order.count == 7 && !i.isMultiple(of:2) ? .indigo : .gray)
            }
            Spacer(minLength:1)
            Button { order.reverse(); first = nil } label: { Image(systemName:"arrow.left.and.right") }.help(tr("镜像"))
            Button { order.shuffle(); first = nil } label: { Image(systemName:"shuffle") }.help(tr("随机"))
            Button { order.sort(); first = nil } label: { Image(systemName:"arrow.counterclockwise") }.help(tr("重置"))
        }
    }
}

struct ChartOptions: View {
    let data: ChartTimeline
    @ObservedObject var live: ChartLive
    var compact = false
    var audioFX: Binding<Bool>?
    var isBusy = false
    var workspace: SongStudio?
    private var tuning: ChartTuning {
        get { live.tuning }
        nonmutating set { live.tuning = newValue }
    }

    private var multiplier: Binding<Double> {
        Binding(get:{ tuning.speed(data) },set:{ tuning.setSpeed(($0 * 100).rounded() / 100,bpm:live.bpm) })
    }
    @ViewBuilder private var speedControls: some View {
        Picker(tr("调速模式"),selection:live.binding.mode) {
            ForEach(data.modes,id:\.self) { Text(verbatim:$0.rawValue).tag($0) }
        }.pickerStyle(.segmented).labelsHidden()
        switch tuning.mode {
        case .normal:
            TuningNumber(live:live,name:"HI-SPEED",range:1...20,step:1,value:Binding(
                get:{ Double(tuning.normalLevel) },set:{ tuning.normalLevel=Int(max(1,min(20,$0.rounded()))) }))
        case .lane:
            TuningNumber(live:live,name:"LANE SPEED",range:1...10,step:0.01,value:Binding(
                get:{ tuning.laneSpeed },set:{ tuning.laneSpeed=min(10,max(1,($0*100).rounded()/100)) }))
        default:
            TuningNumber(live:live,name:"HI-SPEED",range:tuning.mode == .direct ? 0.5...8 : 0.01...10,step:0.01,value:multiplier)
        }
        HStack {
            if data.sdvx {
                Text("BPM \(ChartTimeline.number(data.reference))").foregroundStyle(.secondary)
                Spacer()
                MultiplierReadout(data:data,live:live)
            } else {
                Text(tr("绿字")).foregroundStyle(.green).bold()
                GreenNumber(live:live,value:Binding(get:{ tuning.readout(data,bpm:live.bpm) },
                    set:{ tuning.setGreen($0,bpm:live.bpm) })).frame(width:62,height:23)
                Button(tr("重新锁定")) {
                    tuning.setGreen(tuning.green,bpm:live.bpm)
                }.disabled(tuning.mode != .floating).help(tr("按当前 BPM 恢复目标绿字"))
                Spacer()
                MultiplierReadout(data:data,live:live).foregroundStyle(.secondary)
                Button("−0.5") { tuning.mode = .floating; multiplier.wrappedValue -= 0.5 }.disabled(tuning.mode != .floating)
                Button("+0.5") { tuning.mode = .floating; multiplier.wrappedValue += 0.5 }.disabled(tuning.mode != .floating)
            }
        }.monospacedDigit()
    }
    @ViewBuilder private func trackControl(_ name: String, _ scale: SDVXTrackScale,
                                           _ path: WritableKeyPath<ChartTuning,Double>) -> some View {
        Text(name+" (%)").font(.caption.weight(.semibold))
        TuningNumber(live:live,name:name,range:scale.range,step:0.01,value:Binding(
            get:{ scale.percent(tuning[keyPath:path]) },
            set:{ tuning[keyPath:path] = scale.stored($0) }),snapTrack:true)
    }
    private var heading: some View {
        HStack {
            Text(tr("谱面设置")).font(.headline)
            Spacer()
            if !compact && workspace == nil { Text(verbatim:"\(ChartTimeline.number(live.bpm)) BPM").monospacedDigit() }
            Button(tr("重置")) { tuning = ChartTuning(layout:data.layout) }
        }
    }

    private var covers: some View {
        ForEach(ChartTuning.Cover.allCases,id:\.self) { cover in
            TuningNumber(live:live,name:cover.rawValue,range:0...Double(tuning.limit(cover)),step:1,value:Binding(
                get:{ Double(tuning[cover]) },set:{ tuning[cover] = Int(max(0,min(999,$0.rounded()))) }),cover:cover)
        }
    }

    private var lanes: some View {
        LaneControls(data:data,selection:tuning,live:live,settings:live.binding,
                     compact:compact,audioFX:audioFX,isBusy:isBusy).equatable()
    }

    private func lowerPane(_ studio: SongStudio) -> some View {
        GeometryReader { area in
            ScrollView([.horizontal,.vertical]) {
                LazyVGrid(columns:[GridItem(.adaptive(minimum:324),spacing:16,alignment:.topLeading)],spacing:16) {
                    SongPreviewControls(studio:studio,model:studio.model,embedded:true)
                    VStack(alignment:.leading,spacing:8) {
                        heading
                        speedControls
                        Divider()
                        covers
                    }
                    if let catalog = data.iidx {
                        VStack(alignment:.leading,spacing:10) {
                            IIDXOptions(catalog:catalog,maximum:data.maximumEX,tuning:live.binding)
                            if area.size.width >= 1028 {
                                Divider()
                                lanes
                            }
                        }
                    }
                    if data.iidx == nil || area.size.width < 1028 { lanes }
                }
                .padding(12).frame(width:max(area.size.width,348)).controlSize(.small)
            }
        }
        .background(Color(nsColor:.controlBackgroundColor)).accessibilityIdentifier("chart.iidx.settings")
    }

    @ViewBuilder var body: some View {
        if let workspace { lowerPane(workspace) }
        else { panel }
    }

    private var panel: some View {
        VStack(alignment:.leading,spacing:10) {
            heading
            if let catalog = data.iidx {
                IIDXOptions(catalog:catalog,maximum:data.maximumEX,tuning:live.binding)
                Divider()
            }
            speedControls
            if data.sdvx {
                trackControl(tr("轨道长度"),.length,\.trackLength)
                trackControl(tr("轨道位置"),.position,\.trackPosition)
            }
            Divider()
            if !data.sdvx {
                covers
                Divider()
            }
            lanes
        }.controlSize(.small).padding(compact ? 12 : 16).frame(width:compact ? nil : 400)
    }
}

private struct MultiplierReadout: View {
    let data: ChartTimeline
    let live: ChartLive
    @State private var value: Double?
    var body: some View {
        Text(verbatim:String(format:"×%.2f",value ?? live.tuning.speed(data)))
            .onReceive(live.changes) { value = $0.speed(data) }
    }
}

private struct LaneControls: View, Equatable {
    @State private var listingCues = false
    let data: ChartTimeline
    let selection: ChartTuning
    let live: ChartLive
    let settings: Binding<ChartTuning>
    let compact: Bool
    let audioFX: Binding<Bool>?
    let isBusy: Bool
    static func ==(a: Self,b: Self) -> Bool {
        a.data === b.data && a.compact == b.compact && a.isBusy == b.isBusy &&
            a.selection.display == b.selection.display && a.selection.noticeMS == b.selection.noticeMS && a.selection.stage == b.selection.stage && a.selection.side == b.selection.side &&
            a.selection.left == b.selection.left && a.selection.right == b.selection.right &&
            a.selection.trackMotion == b.selection.trackMotion && a.selection.chartVisuals == b.selection.chartVisuals &&
            a.selection.laserColors == b.selection.laserColors
    }
    private func laserPicker(_ side: Int) -> some View {
        let name = side == 0 ? tr("左激光") : tr("右激光")
        return HStack(spacing:6) {
            Text(name).font(.caption.weight(.semibold))
            if compact { Spacer(minLength:0) }
            ForEach(ChartLaserColor.allCases,id:\.self) { color in
                let selected = selection.laserColors[side] == color
                Button { settings.laserColors[side].wrappedValue = color } label: {
                    RoundedRectangle(cornerRadius:5)
                        .fill(Color(nsColor:color.tint)).frame(width:22,height:20)
                        .overlay {
                            if selected { Image(systemName:"checkmark").font(.caption.bold()).foregroundStyle(.black) }
                        }
                }
                .buttonStyle(.plain).help(color.name).accessibilityLabel(name+" "+color.name)
                .accessibilityAddTraits(selected ? .isSelected : [])
            }
        }
    }
    var body: some View {
        VStack(alignment:.leading,spacing:10) {
            if data.sdvx {
                VStack(alignment:.leading,spacing:8) {
                    Toggle(tr("轨道特效"),isOn:settings.trackMotion).help(tr("旋转、倾斜和缩放"))
                        .accessibilityIdentifier("chart.motion")
                    HStack(spacing:6) {
                    Toggle(tr("谱面特效"),isOn:settings.chartVisuals).help(tr("键光、轨道分离、颜色和小节线"))
                        .accessibilityIdentifier("chart.visuals")
                    if !data.cues.isEmpty {
                        Button { listingCues.toggle() } label: { Image(systemName:"info.circle") }
                            .buttonStyle(.plain).help(tr("演出指令")).accessibilityLabel(tr("演出指令"))
                            .popover(isPresented:$listingCues) {
                                ScrollView {
                                    LazyVStack(alignment:.leading,spacing:5) {
                                        ForEach(data.cues.indices,id:\.self) { i in
                                            Text(verbatim:data.cues[i].description)
                                                .font(.system(.caption,design:.monospaced)).textSelection(.enabled)
                                        }
                                    }.frame(maxWidth:.infinity,alignment:.leading).padding(12)
                                }.frame(width:340,height:min(240,CGFloat(data.cues.count)*22+30))
                            }
                    }
                    }
                    if selection.chartVisuals && data.hasImmersiveScene {
                        Toggle(tr("沉浸式Live2D"),isOn:settings.display.immersive)
                            .help(tr("按谱面指令暂时隐藏游戏信息"))
                            .accessibilityIdentifier("sdvx.immersive")
                    }
                    if selection.chartVisuals && data.laserStarts.contains(where:{ !$0.isEmpty }) {
                        Picker(tr("旋钮提示"),selection:settings.noticeMS) {
                            Text(tr("自动")).tag(0)
                            Text(tr("关闭提示")).tag(-1)
                            ForEach([250,400,500,600,750,1000,1500],id:\.self) {
                                Text(verbatim:"\($0) ms").tag($0)
                            }
                        }.pickerStyle(.menu)
                    }
                    if let audioFX {
                        Toggle(tr("谱面音效"),isOn:audioFX).disabled(isBusy).help(tr("FX 键和激光音效"))
                            .accessibilityIdentifier("chart.audioFX")
                    }
                }.toggleStyle(.switch)
                if let catalog = data.stage {
                    Divider()
                    SDVXDisplayOptions(selection:settings.display)
                    Divider()
                    StageControls(catalog:catalog,selection:settings.stage,hud:settings.display.hud)
                    if selection.stage.live2D || selection.stage.nemsys {
                        DisclosureGroup(tr("大小与位置")+" (%)") {
                            if selection.stage.live2D {
                                Text("Live2D").font(.caption)
                                TuningNumber(live:live,name:"Live2D",range:70...140,step:1,value:settings.actorSize)
                                Text(tr("Live2D 纵向偏移")).font(.caption)
                                TuningNumber(live:live,name:tr("Live2D 纵向偏移"),range:-20...20,step:1,value:settings.actorOffset)
                            }
                            if selection.stage.nemsys {
                                Text("NEMSYS").font(.caption)
                                TuningNumber(live:live,name:"NEMSYS",range:80...125,step:1,value:settings.deckSize)
                            }
                        }.font(.caption.weight(.semibold))
                    }
                }
                Divider()
                if compact {
                    laserPicker(0)
                    laserPicker(1)
                } else { HStack { laserPicker(0); Spacer(); laserPicker(1) } }
                Divider()
            }
            HStack {
                Text(tr("轨道顺序")).font(.headline)
                Text(tr("点两个键交换")).font(.caption).foregroundStyle(.secondary).lineLimit(1)
                Spacer()
                if !data.sdvx {
                    Picker(tr("侧别"),selection:settings.side) {
                        ForEach(data.sides,id:\.self) { Text(verbatim:$0.rawValue).tag($0) }
                    }.labelsHidden().pickerStyle(.segmented).fixedSize()
                }
            }
            if data.layout != "dp" || selection.side != .right {
                DeckOrder(name:data.sdvx ? "BT" : selection.side == .right ? "2P" : "1P",order:settings.left)
            }
            if data.layout == "dp" && selection.side != .left { DeckOrder(name:"2P",order:settings.right) }
        }
    }
}

private struct StageControls: View {
    let catalog: SDVXStageCatalog
    let selection: Binding<StageSelection>
    let hud: Binding<Bool>

    private func row(_ label: String, _ enabled: Binding<Bool>, _ choice: Binding<String>,
                     _ names: [String], _ automatic: String, version: Bool = false) -> some View {
        let selected = choice.wrappedValue
        let hint = automatic.isEmpty ? tr("未匹配，可手选") : version ? tr("版本默认") : tr("自动匹配")
        func title(_ path: String) -> String {
            if version, let name = catalog.deck_titles?[path] { return name }
            return String(path.split(separator:"/").last ?? "").replacingOccurrences(of:".model3.json",with:"")
        }
        return VStack(alignment:.leading,spacing:3) {
            Toggle(label,isOn:enabled).toggleStyle(.switch).disabled(names.isEmpty && automatic.isEmpty)
            if enabled.wrappedValue && !names.isEmpty {
                Menu {
                    Picker(label,selection:choice) {
                        Text(verbatim:automatic.isEmpty ? tr("无自动匹配") : hint + " · " + title(automatic)).tag("")
                        Divider()
                        ForEach(names,id:\.self) { name in
                            Text(verbatim:title(name)).tag(name)
                        }
                    }.pickerStyle(.inline).labelsHidden()
                } label: {
                    Text(verbatim:selected.isEmpty ? hint : title(selected)).lineLimit(1).truncationMode(.middle)
                }.help(selected.isEmpty ? automatic : title(selected) + " · " + selected)
                    .frame(maxWidth:.infinity)
            }
        }
    }

    var body: some View {
        if let newest = catalog.themes.first {
            Toggle(tr("游戏界面"),isOn:hud).toggleStyle(.switch)
            Picker(tr("界面版本"),selection:selection.version) {
                ForEach(catalog.themes,id:\.id) { theme in
                    let latest = theme.id == newest.id
                    let detail = [latest ? tr("最新") : "",theme.lane_only ? tr("仅轨道") : ""]
                        .filter { !$0.isEmpty }.joined(separator:" · ")
                    Text(verbatim:"SDVX \(theme.id)" + (detail.isEmpty ? "" : " · " + detail)).tag(latest ? 0 : theme.id)
                }
            }.pickerStyle(.menu)
        }
        row(tr("外部背景"),selection.background,selection.scene,catalog.backgrounds,catalog.background)
        row("Live2D",selection.live2D,selection.actor,catalog.models,catalog.actors.map {
            URL(fileURLWithPath:$0).deletingLastPathComponent().lastPathComponent
        }.joined(separator:", "))
        row("NEMSYS",selection.nemsys,selection.deck,catalog.decks,catalog.theme(selection.wrappedValue.version)?.has_controller == true ? "game_nemsys.ifs" : catalog.default_deck,version:true)
    }
}

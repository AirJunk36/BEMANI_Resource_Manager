import SwiftUI

// A green number is 600 units per second. Changing tempo moves the highway,
// never the media clock. Only an explicit re-lock changes the reference BPM.
struct ChartTuning: Equatable {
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
    var top = 0, bottom = 0, lift = 0
    var left = Array(1...7), right = Array(1...7)
    var visible: Double { Double(1000 - top - bottom - lift) / 1000 }

    init(layout: String) {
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
    func limit(_ cover: Cover) -> Int { 999 - top - bottom - lift + self[cover] }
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
    private var saved: [String:(ObjectIdentifier,ChartTuning)] = [:]
    subscript(data: ChartTimeline) -> ChartTuning {
        get {
            guard let (id,value) = saved[data.layout] else { return ChartTuning(layout:data.layout) }
            var tuning = value
            if id != ObjectIdentifier(data) { tuning.anchor = nil }
            return tuning
        }
        set { saved[data.layout] = (ObjectIdentifier(data),newValue) }
    }
}

final class ChartLive: ObservableObject {
    @Published var bpm: Double
    @Published var scroll: Double
    init(_ bpm: Double) { self.bpm = bpm; self.scroll = bpm }
}

private struct TuningNumber: View {
    let name: String
    let range: ClosedRange<Double>
    let step: Double
    @Binding var value: Double
    var green = false

    var body: some View {
        HStack(spacing:8) {
            Text(name).font(.system(size:11,weight:.semibold)).lineLimit(1).frame(width:88,alignment:.leading)
            if range.upperBound > range.lowerBound {
                Slider(value:$value,in:range,step:step).labelsHidden().accessibilityLabel(name)
            } else {
                Slider(value:.constant(0),in:0...1).disabled(true)
            }
            TextField(name,value:$value,format:.number.grouping(.never).precision(.fractionLength(step == 1 ? 0 : 2)))
                .monospacedDigit().multilineTextAlignment(.trailing).frame(width:62)
                .foregroundStyle(green ? Color.green : Color.primary).textFieldStyle(.roundedBorder)
            Stepper(name, onIncrement:{ value += step }, onDecrement:{ value -= step }).labelsHidden()
        }
    }
}

private struct DeckOrder: View {
    let name: String
    @Binding var order: [Int]
    @State private var first: Int?

    var body: some View {
        HStack(spacing:4) {
            Text(name).font(.caption.bold()).frame(width:21,alignment:.leading)
            ForEach(order.indices,id:\.self) { i in
                Button {
                    if let first { order.swapAt(first,i); self.first = nil }
                    else { first = i }
                } label: {
                    Text(verbatim:order.count == 4 ? ["A","B","C","D"][order[i]-1] : String(order[i]))
                        .monospacedDigit().frame(width:17,height:19)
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
    @Binding var tuning: ChartTuning

    private var multiplier: Binding<Double> {
        Binding(get:{ tuning.speed(data) },set:{ tuning.setSpeed(($0 * 100).rounded() / 100,bpm:live.bpm) })
    }
    @ViewBuilder private var speedControls: some View {
        Picker(tr("调速模式"),selection:$tuning.mode) {
            ForEach(data.modes,id:\.self) { Text(verbatim:$0.rawValue).tag($0) }
        }.pickerStyle(.segmented).labelsHidden()
        switch tuning.mode {
        case .normal:
            TuningNumber(name:"HI-SPEED",range:1...20,step:1,value:Binding(
                get:{ Double(tuning.normalLevel) },set:{ tuning.normalLevel=Int(max(1,min(20,$0.rounded()))) }))
        case .lane:
            TuningNumber(name:"LANE SPEED",range:1...10,step:0.01,value:Binding(
                get:{ tuning.laneSpeed },set:{ tuning.laneSpeed=min(10,max(1,($0*100).rounded()/100)) }))
        default:
            TuningNumber(name:"HI-SPEED",range:tuning.mode == .direct ? 0.5...8 : 0.01...10,step:0.01,value:multiplier)
        }
        HStack {
            if data.sdvx {
                Text("BPM \(ChartTimeline.number(data.reference))").foregroundStyle(.secondary)
                Spacer()
                Text(verbatim:String(format:"×%.2f",tuning.speed(data)))
            } else {
                Text(tr("绿字")).foregroundStyle(.green).bold()
                TextField(tr("绿字"),value:Binding(get:{ tuning.readout(data,bpm:live.bpm) },
                    set:{ tuning.setGreen($0,bpm:live.bpm) }),format:.number.grouping(.never).precision(.fractionLength(0)))
                    .multilineTextAlignment(.trailing).textFieldStyle(.roundedBorder).frame(width:62)
                Button(tr("重新锁定")) {
                    tuning.setGreen(tuning.green,bpm:live.bpm)
                }.disabled(tuning.mode != .floating).help(tr("按当前 BPM 恢复目标绿字"))
                Spacer()
                Text(verbatim:String(format:"×%.2f",tuning.speed(data))).foregroundStyle(.secondary)
                Button("−0.5") { tuning.mode = .floating; multiplier.wrappedValue -= 0.5 }.disabled(tuning.mode != .floating)
                Button("+0.5") { tuning.mode = .floating; multiplier.wrappedValue += 0.5 }.disabled(tuning.mode != .floating)
            }
        }.monospacedDigit()
    }
    var body: some View {
        VStack(alignment:.leading,spacing:10) {
            HStack {
                Text(tr("谱面设置")).font(.headline)
                Spacer()
                Text(verbatim:"\(ChartTimeline.number(live.bpm)) BPM").monospacedDigit()
                Button(tr("重置")) { tuning = ChartTuning(layout:data.layout) }
            }
            speedControls
            Divider()
            ForEach(ChartTuning.Cover.allCases,id:\.self) { cover in
                TuningNumber(name:cover.rawValue,range:0...Double(tuning.limit(cover)),step:1,value:Binding(
                    get:{ Double(tuning[cover]) },set:{ tuning[cover] = Int(max(0,min(999,$0.rounded()))) }))
            }
            Divider()
            HStack {
                Text(tr("轨道顺序")).font(.headline)
                Text(tr("点两个键交换")).foregroundStyle(.secondary)
                Spacer()
                if !data.sdvx {
                    Picker(tr("侧别"),selection:$tuning.side) {
                        ForEach(data.sides,id:\.self) { Text(verbatim:$0.rawValue).tag($0) }
                    }.labelsHidden().pickerStyle(.segmented).fixedSize()
                }
            }
            if data.layout != "dp" || tuning.side != .right {
                DeckOrder(name:data.sdvx ? "BT" : tuning.side == .right ? "2P" : "1P",order:$tuning.left)
            }
            if data.layout == "dp" && tuning.side != .left { DeckOrder(name:"2P",order:$tuning.right) }
        }.controlSize(.small).padding(16).frame(width:400)
    }
}

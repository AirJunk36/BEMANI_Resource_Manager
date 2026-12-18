import SwiftUI

struct SDVXRandom: Codable, Equatable {
    var mode = "uc"
    var seed = Int.random(in:1...Int(Int32.max))
    var weights = [25.0,25.0,25.0,25.0]
    static let types = ["S-CRITICAL","CRITICAL","NEAR","ERROR"]
}

/// Only patterns that can miss affect the music mix. Display changes never
/// schedule a new render or reset the song clock.
struct SDVXAudioRun: Equatable {
    let random: SDVXRandom
    let gauge: String
    let ars: Bool
    init?(_ display: ChartTuning.Display) {
        guard display.judgement == "random" else { return nil }
        let r = display.random
        guard r.mode == "clear" || r.mode == "crash" ||
              (r.mode == "custom" && (r.weights.last ?? 0) > 0) else { return nil }
        random = r
        gauge = display.gauge.simulation
        ars = display.gauge.ars && display.gauge.supportsARS
    }
    var key: String { "\(random.mode)/\(random.seed)/\(random.weights)/\(gauge)/\(ars)" }
    var request: [String:Any] {
        ["mode":random.mode,"weights":random.weights,"seed":random.seed,"gauge":gauge,"ars":ars]
    }
}

struct SDVXRunOptions: View {
    @Binding var display: ChartTuning.Display
    private var custom: Binding<SDVXRandom> { $display.random }
    private var sum: Double { max(1,display.random.weights.reduce(0,+)) }
    private func weight(_ i: Int) -> Binding<Double> {
        Binding(get:{ display.random.weights[i] },set:{ input in
            var updated = display.random
            updated.weights[i] = min(100,max(0,input))
            if updated.weights.contains(where: { $0>0 }) { display.random = updated }
        })
    }
    var body: some View {
        if display.judgement == "random" {
            Picker(tr("随机模式"),selection:custom.mode) {
                Text("UC").tag("uc")
                Text("PUC").tag("puc")
                Text("S-PUC").tag("spuc")
                Text(tr("随机 Clear")).tag("clear")
                Text(tr("随机 Crash")).tag("crash")
                Text(tr("自定义")).tag("custom")
            }
            if display.random.mode == "custom" {
                ForEach(0..<4,id:\.self) { i in
                    let value = weight(i)
                    let enabled = value.wrappedValue > 0
                    HStack(spacing:4) {
                        Toggle(SDVXRandom.types[i],isOn:Binding(get:{ enabled },set:{ value.wrappedValue = $0 ? 25 : 0 }))
                            .toggleStyle(.checkbox).font(.system(size:10))
                            .disabled(enabled && display.random.weights.filter { $0 > 0 }.count == 1)
                        Spacer(minLength:0)
                        TextField("",value:value,format:.number.precision(.fractionLength(0...2)))
                            .multilineTextAlignment(.trailing).frame(width:39).disabled(!enabled)
                        Text(String(format:"%.1f%%",value.wrappedValue/sum*100))
                            .monospacedDigit().font(.system(size:10)).frame(width:40,alignment:.trailing)
                    }
                }
            }
            Button(tr("重抽"),systemImage:"arrow.clockwise") {
                display.random.seed = Int.random(in:1...Int(Int32.max))
            }.disabled(display.random.mode == "spuc")
        }
        Picker(tr("分数"),selection:$display.score) {
            Text(tr("关闭分数")).tag("")
            Text(tr("EX分数")).tag("score_only_ex")
            Text(tr("普通 + EX")).tag("score_ex")
        }
    }
}

struct SDVXRun: Decodable {
    // Time, judgment, chain, score, EX, life, ARS, max chain, lane, EX lost.
    let frames: [[Double]]
    let result: String
    let max_ex: Int
    let misses: [[Double]]?
    let timing: [[Double]]?

    func feedback(_ seconds: Double, threshold:Int, duration:Double) -> [Double]? {
        guard threshold > 0, let timing else { return nil }
        var i = lowerBound(timing.count) { timing[$0][0] > seconds } - 1
        // A perfect tap or an unmeasured miss must not erase a visible cue.
        while i >= 0, seconds-timing[i][0] < duration {
            if timing[i][2] != 0 && Int(timing[i][1]) >= threshold { return timing[i] }
            i -= 1
        }
        return nil
    }

    func missed(_ lane:Int, at time:Double) -> Bool {
        guard let misses, misses.indices.contains(lane) else { return false }
        let changes = misses[lane]
        return lowerBound(changes.count) { changes[$0] > time+1e-7 } % 2 == 1
    }

    func current(_ seconds: Double) -> [Double]? {
        let index = lowerBound(frames.count) { frames[$0][0] > seconds }
        return index > 0 ? frames[index-1] : nil
    }
    func gauge(_ seconds:Double, initial:Double) -> Double {
        let end = lowerBound(frames.count) { frames[$0][0] > seconds }
        guard end > 0 else { return initial }
        let start = lowerBound(end) { frames[$0][0] >= seconds-0.12 }
        var value = start > 0 ? frames[start-1][5] : initial
        for i in start..<end {
            let before = i > 0 ? frames[i-1][5] : initial
            let age = min(1,max(0,(seconds-frames[i][0])/0.12))
            let eased = age*age*(3-2*age)
            value += (frames[i][5]-before)*eased
        }
        return min(100,max(0,value))
    }
    func outcome(_ seconds:Double, lane:Int, fallback:String) -> String {
        if missed(lane,at:seconds) { return "error" }
        let start = lowerBound(frames.count) { frames[$0][0] >= seconds-0.0001 }
        for i in start..<frames.count {
            if frames[i][0] > seconds+0.0001 { break }
            if Int(frames[i][8]) == lane {
                return ["scritical","critical","near","error"][Int(frames[i][1])]
            }
        }
        return fallback == "random" ? "critical" : fallback
    }
}

@MainActor final class SDVXPerformance {
    private struct Key: Equatable {
        let path, mode, gauge: String
        let ars: Bool
        let mix: SDVXRandom?
    }
    private var key: Key?
    private var task: Task<Void,Never>?
    private(set) var run: SDVXRun?
    func waitForLoad() async { await task?.value }

    func load(_ data: ChartTimeline, display:ChartTuning.Display, view:ChartCanvas) {
        guard let worker = data.skinCore, let path = data.stage?.chart ?? data.vox else { return }
        let mix = display.judgement == "random" ? display.random : nil
        let next = Key(path:path,mode:mix?.mode ?? display.judgement,gauge:display.gauge.simulation,
                       ars:display.gauge.ars && display.gauge.supportsARS,mix:mix)
        guard next != key else { return }
        // Do not show an old ARS/life timeline while settings rerender.
        run = nil
        key = next
        task?.cancel()
        task = Task { [weak self, weak view] in
            do {
                try await Task.sleep(for:.milliseconds(45))
                let run = try await worker.decoded(SDVXRun.self,"sdvx_run",[
                    "chart":path,"mode":next.mode,"gauge":next.gauge,"ars":next.ars,
                    "weights":mix?.weights ?? [],"seed":mix?.seed ?? 0])
                guard !Task.isCancelled, self?.key == next else { return }
                self?.run = run
                view?.needsDisplay = true
            } catch {
                if !Task.isCancelled { self?.key = nil; view?.stage?.reportHUD(error) }
            }
        }
    }

    func stop() {
        task?.cancel()
        key = nil
        run = nil
    }
}

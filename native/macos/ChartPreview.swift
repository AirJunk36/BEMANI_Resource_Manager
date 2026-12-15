import AVKit
import SwiftUI

/// A long hold can start well before a seek. Index the maximum end so that
/// finding the first visible event doesn't require scanning from the start.
struct ChartTrack {
    let events: [[Double]]
    private let ends: [Double]

    init(_ events: [[Double]]) {
        self.events = events
        var latest = 0.0
        ends = events.map { latest = max(latest, $0[1]); return latest }
    }

    func visible(from start: Double, to end: Double) -> ArraySlice<[Double]> {
        let first = lowerBound(ends.count) { ends[$0] >= start }
        let last = lowerBound(events.count) { events[$0][0] > end }
        return events[first..<last]
    }
}

private func lowerBound(_ count: Int, _ matches: (Int) -> Bool) -> Int {
    var low = 0, high = count
    while low < high {
        let mid = (low + high) / 2
        if matches(mid) { high = mid } else { low = mid + 1 }
    }
    return low
}

final class ChartTimeline: Decodable {
    let layout: String
    let notes, lasers: ChartTrack
    let bars: [Double]
    let tempos: [[Double]]

    private enum Key: CodingKey { case layout, notes, lasers, bars, tempos }
    init(from decoder: Decoder) throws {
        let data = try decoder.container(keyedBy: Key.self)
        layout = try data.decode(String.self, forKey: .layout)
        notes = ChartTrack(try data.decode([[Double]].self, forKey: .notes))
        lasers = ChartTrack(try data.decode([[Double]].self, forKey: .lasers))
        bars = try data.decode([Double].self, forKey: .bars)
        tempos = try data.decode([[Double]].self, forKey: .tempos)
    }
}

struct ChartPreview: View {
    let player: AVPlayer
    let timeline: ChartTimeline?
    let error: String
    @State private var span = 3

    var body: some View {
        ZStack {
            Color(nsColor:ChartCanvas.background)
            if let timeline {
                ChartSurface(player:player, timeline:timeline, span:Double(span))
                VStack {
                    HStack {
                        Spacer()
                        Menu {
                            Picker(tr("显示时长"), selection:$span) {
                                ForEach([2, 3, 5], id:\.self) { Text("\($0) s").tag($0) }
                            }
                        } label: { Text("\(span) s").monospacedDigit() }
                        .menuStyle(.borderlessButton).fixedSize().controlSize(.small)
                        .help(tr("显示时长")).environment(\.colorScheme, .dark)
                    }
                    Spacer()
                }.padding(7)
            } else if !error.isEmpty {
                Text(tr(error)).foregroundStyle(.white).padding()
            } else {
                ProgressView(tr("正在读取谱面…")).controlSize(.small).environment(\.colorScheme, .dark)
            }
        }.clipShape(RoundedRectangle(cornerRadius:7)).frame(minHeight:112)
    }
}

private struct ChartSurface: NSViewRepresentable {
    let player: AVPlayer
    let timeline: ChartTimeline
    let span: Double

    func makeNSView(context: Context) -> ChartCanvas { ChartCanvas() }
    func updateNSView(_ view: ChartCanvas, context: Context) {
        view.configure(player:player, timeline:timeline, span:span)
    }
    static func dismantleNSView(_ view: ChartCanvas, coordinator: ()) { view.stop() }
}

/// Only this view is invalidated by the player's clock, never the resource list.
final class ChartCanvas: NSView {
    static let background = NSColor(srgbRed:0.063, green:0.082, blue:0.12, alpha:1)
    private let laneColors: [NSColor] = [
        NSColor(white:1, alpha:0.066), NSColor(white:1, alpha:0.018),
        NSColor(srgbRed:0.92, green:0.33, blue:0.43, alpha:0.11)
    ]
    private let keyColors = [NSColor(white:0.95, alpha:1), NSColor.systemCyan, NSColor.systemPink, NSColor.systemOrange]
    private var source: AVPlayer?
    private var observer: Any?
    private var timeline: ChartTimeline?
    private var span = 3.0
    private(set) var position = 0.0
    private var labels: [NSAttributedString] = []
    private var heading = ""
    override var isFlipped: Bool { true }
    override var isOpaque: Bool { true }

    func configure(player: AVPlayer, timeline: ChartTimeline, span: Double) {
        let heading = "\(timeline.layout.uppercased())  ·  \(tr("音符")) \(timeline.notes.events.count)"
        if self.timeline !== timeline || self.span != span || self.heading != heading {
            self.timeline = timeline; self.span = span; self.heading = heading
            setAccessibilityLabel("\(tr("谱面预览")) · \(heading)")
            let deck = ["1","2","3","4","5","6","7"]
            let names = timeline.layout == "sdvx" ? ["A","B","C","D"] :
                ["SC"] + deck + (timeline.layout == "dp" ? deck + ["SC"] : [])
            labels = names.map { label($0) }
            needsDisplay = true
        }
        guard player !== source else { return }
        stop()
        source = player
        observer = player.addPeriodicTimeObserver(forInterval:CMTime(value:1,timescale:60), queue:.main) { [weak self] _ in
            self?.tick()
        }
        NotificationCenter.default.addObserver(self, selector:#selector(jump(_:)), name:.AVPlayerItemTimeJumped, object:nil)
        tick()
    }

    @objc private func jump(_ event: Notification) {
        if let item = event.object as? AVPlayerItem, item === source?.currentItem { tick() }
    }
    private func tick() {
        let time = source?.currentTime().seconds ?? 0
        let value = time.isFinite ? max(0,time) : 0
        if value != position { position = value; needsDisplay = true }
    }
    func stop() {
        if let observer { source?.removeTimeObserver(observer) }
        NotificationCenter.default.removeObserver(self)
        observer = nil; source = nil
    }
    private func label(_ value: String) -> NSAttributedString {
        NSAttributedString(string:value, attributes:[
            .font:NSFont.monospacedDigitSystemFont(ofSize:11,weight:.medium),
            .foregroundColor:NSColor(white:0.83,alpha:1)])
    }
    override func draw(_ dirtyRect: NSRect) {
        Self.background.setFill(); bounds.fill()
        guard let data = timeline, let ctx = NSGraphicsContext.current?.cgContext,
              bounds.width >= 80, bounds.height >= 80 else { return }
        let sdvx = data.layout == "sdvx", count = labels.count
        let width = min(bounds.width - 16, CGFloat(count) * (sdvx ? 86 : 48))
        let x = (bounds.width - width) / 2, key = width / CGFloat(count)
        let cursor = bounds.height - 25, top = 30.0
        let scale = (cursor - top) / span
        let start = position - 0.06, end = position + span
        func y(_ t: Double) -> CGFloat { cursor - (t - position) * scale }
        func fill(_ color: NSColor, _ left: CGFloat, _ y: CGFloat, _ w: CGFloat, _ h: CGFloat) {
            ctx.setFillColor(color.cgColor); ctx.fill(CGRect(x:left, y:y, width:w, height:h))
        }
        let tempo = lowerBound(data.tempos.count) { data.tempos[$0][0] > position }
        let bpm = tempo == 0 ? "" : String(format:"%.4g BPM",data.tempos[tempo-1][1])
        let title = bounds.width >= 280 ? heading : data.layout.uppercased()
        label(title).draw(at:NSPoint(x:10,y:8))
        if bounds.width >= 175 { label(bpm).draw(at:NSPoint(x:bounds.width - 135,y:8)) }
        for lane in labels.indices {
            let left = x + CGFloat(lane) * key
            let shade = sdvx ? (lane == 1 || lane == 2 ? 1 : 0) : lane == 0 || lane == 15 ? 2 : (lane < 8 ? lane + 1 : lane) % 2
            fill(laneColors[shade],left,top,key-1,cursor-top)
            let text = labels[lane], size = text.size()
            if size.width <= key { text.draw(at:NSPoint(x:left+(key-size.width)/2,y:cursor+6)) }
        }
        ctx.saveGState()
        ctx.clip(to:CGRect(x:x,y:top,width:width,height:cursor-top+4))
        var bar = lowerBound(data.bars.count) { data.bars[$0] >= start }
        while bar < data.bars.count, data.bars[bar] <= end {
            fill(NSColor(white:1,alpha:0.22),x,y(data.bars[bar]),width,1)
            bar += 1
        }
        let notes = data.notes.visible(from:start,to:end)
        func drawNote(_ event: [Double], fx: Bool) {
            let lane = Int(event[2])
            let col = fx ? (lane - 4) * 2 : lane
            let left = x + CGFloat(col) * key + 1, w = key * (fx ? 2 : 1) - 3
            let color = keyColors[fx ? 3 : sdvx ? 0 : lane == 0 || lane == 15 ? 2 : (lane < 8 ? lane+1 : lane) % 2]
            let head = min(cursor,y(event[0])), tail = y(event[1])
            if event[1] > event[0], tail < head {
                let active = event[0] <= position
                fill(color.withAlphaComponent(active ? 0.7 : 0.36),left,tail,w,head-tail)
                fill(color,left,tail-1,w,2)
            }
            fill(color,left,head-3,w,fx ? 7 : 5)
        }
        if sdvx {
            for note in notes where note[2] >= 4 && note[1] >= start { drawNote(note,fx:true) }
        }
        for note in notes where (!sdvx || note[2] < 4) && note[1] >= start { drawNote(note,fx:false) }
        ctx.setLineCap(.round)
        for segment in data.lasers.visible(from:start,to:end) where segment[1] >= start {
            let color = keyColors[1 + Int(segment[2])]
            ctx.setStrokeColor(color.cgColor); ctx.setLineWidth(min(7, key * 0.15))
            ctx.move(to:CGPoint(x:x+4+(width-8)*segment[3], y:y(segment[0])))
            ctx.addLine(to:CGPoint(x:x+4+(width-8)*segment[4], y:y(segment[1])))
            ctx.strokePath()
        }
        ctx.restoreGState()
        fill(.systemMint,x,cursor,width,2)
    }
}

@MainActor
final class BmsPreviewSession: ObservableObject {
    let player = AVPlayer()
    @Published var timeline: ChartTimeline?
    @Published var error = ""
    @Published var ready = false
    private var worker: Backend?

    func load(home: URL, path: String) async {
        do {
            let backend = try Backend(home:home, background:true)
            worker = backend
            let data = try await backend.decoded(ChartTimeline.self,"bms_chart_preview",["path":path])
            guard !Task.isCancelled, worker === backend else { return }
            timeline = data
            let audio = try await backend.decoded(PreviewInfo.self,"prepare_bms_preview",["path":path])
            guard !Task.isCancelled, worker === backend else { return }
            guard let file = audio.path else { throw BackendError(message:"预览未生成") }
            player.replaceCurrentItem(with:AVPlayerItem(url:URL(fileURLWithPath:file)))
            ready = true
        } catch {
            if !Task.isCancelled { self.error = error.localizedDescription }
        }
    }
    func stop() {
        player.pause(); player.replaceCurrentItem(with:nil)
        worker?.stop(); worker = nil; ready = false
    }
}

struct BmsChartPreview: View {
    let home: URL
    let path: String
    @StateObject private var session = BmsPreviewSession()
    @Environment(\.dismiss) private var dismiss

    var body: some View {
        VStack(spacing:10) {
            HStack {
                Text(URL(fileURLWithPath:path).lastPathComponent).font(.headline).lineLimit(1).truncationMode(.middle)
                Spacer()
                Button(tr("关闭")) { dismiss() }.keyboardShortcut(.cancelAction)
            }
            ChartPreview(player:session.player,timeline:session.timeline,error:session.error)
            if session.ready {
                NativeMediaPlayer(player:session.player).frame(height:48)
            } else if session.timeline != nil {
                if session.error.isEmpty { ProgressView(tr("正在准备音频…")).controlSize(.small).frame(height:48) }
                else { Text(tr(session.error)).lineLimit(2).frame(height:48) }
            }
        }
        .padding(16).frame(width:600,height:520)
        .task { await session.load(home:home,path:path) }
        .onDisappear { session.stop() }
    }
}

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
    let clock: [[Double]]
    let reference: Double
    let normal: [Int]
    var sdvx: Bool { layout == "sdvx" }
    var modes: [ChartTuning.Mode] { sdvx ? [.lane,.direct] : [.normal,.floating,.classic] }
    var sides: [ChartTuning.Side] { layout == "dp" ? [.left,.both,.right] : [.left,.right] }

    private enum Key: CodingKey { case layout, notes, lasers, bars, clock, reference, normal }
    init(from decoder: Decoder) throws {
        let data = try decoder.container(keyedBy: Key.self)
        layout = try data.decode(String.self, forKey: .layout)
        notes = ChartTrack(try data.decode([[Double]].self, forKey: .notes))
        lasers = ChartTrack(try data.decode([[Double]].self, forKey: .lasers))
        bars = try data.decode([Double].self, forKey: .bars)
        clock = try data.decode([[Double]].self, forKey: .clock)
        reference = try data.decode(Double.self, forKey: .reference)
        normal = try data.decode([Int].self, forKey: .normal)
    }
    static func number(_ bpm: Double) -> String { String(format:"%.5g",bpm) }
    func segment(at seconds: Double) -> [Double] {
        clock[max(0,lowerBound(clock.count) { clock[$0][0] > seconds } - 1)]
    }
    func beat(at seconds: Double) -> Double {
        let s = segment(at:seconds)
        return s[1] + (seconds - s[0]) * s[3]
    }
    // Use the last segment for duplicate beats on either side of a STOP.
    func seconds(atBeat beat: Double) -> Double {
        let s = clock[max(0,lowerBound(clock.count) { clock[$0][1] > beat } - 1)]
        return s[3] > 0 ? s[0] + (beat - s[1]) / s[3] : .infinity
    }
}

struct ChartPreview: View {
    let player: AVPlayer
    let timeline: ChartTimeline?
    let error: String
    var preferences = ChartPreferences()

    var body: some View {
        ZStack {
            Color(nsColor:ChartCanvas.background)
            if let timeline {
                ChartHighway(player:player,data:timeline,preferences:preferences).id(ObjectIdentifier(timeline))
            } else if !error.isEmpty {
                Text(tr(error)).foregroundStyle(.white).padding()
            } else {
                ProgressView(tr("正在读取谱面…")).controlSize(.small).environment(\.colorScheme, .dark)
            }
        }.clipShape(RoundedRectangle(cornerRadius:7)).frame(minHeight:112)
    }
}

private struct ChartHighway: View {
    let player: AVPlayer
    let data: ChartTimeline
    let preferences: ChartPreferences
    @State private var tuning: ChartTuning
    @StateObject private var live: ChartLive
    @State private var configuring = false

    init(player: AVPlayer, data: ChartTimeline, preferences: ChartPreferences) {
        self.player = player; self.data = data; self.preferences = preferences
        _tuning = State(initialValue:preferences[data])
        _live = StateObject(wrappedValue:ChartLive(data.clock[0][2]))
    }

    var body: some View {
        VStack(spacing:0) {
            HStack(spacing:6) {
                if !data.sdvx {
                    Menu {
                        Picker(tr("侧别"),selection:$tuning.side) {
                            ForEach(data.sides,id:\.self) { Text(verbatim:$0.rawValue).tag($0) }
                        }
                    } label: { Text(verbatim:tuning.side.rawValue) }
                    .menuStyle(.borderlessButton).fixedSize().help(tr("侧别"))
                }
                Text(verbatim:"\(ChartTimeline.number(live.bpm)) BPM")
                    .lineLimit(1).minimumScaleFactor(0.7).foregroundStyle(.secondary)
                Spacer(minLength:0)
                Button { configuring.toggle() } label: {
                    HStack(spacing:6) {
                        let n = tuning.readout(data,bpm:data.sdvx ? live.scroll : live.bpm)
                        Text(verbatim:tuning.mode == .normal ? "NHS \(tuning.normalLevel)" :
                            String(format:"%@ %.2f",data.sdvx ? "HS" : tuning.mode.rawValue,tuning.speed(data)))
                        Text(verbatim:live.scroll == 0 ? "STOP" : data.sdvx ? String(format:"LS %.2f",n) : String(format:"%.0f",n))
                            .foregroundStyle(data.sdvx ? .cyan : .green)
                        Image(systemName:"slider.horizontal.3")
                    }.lineLimit(1).minimumScaleFactor(0.72).padding(.vertical,2)
                }
                .accessibilityIdentifier("chart.settings").help(tr("谱面设置"))
                .popover(isPresented:$configuring) { ChartOptions(data:data,live:live,tuning:$tuning) }
            }
            .padding(.horizontal,9).frame(height:34).font(.system(size:11,weight:.semibold))
            .controlSize(.small).monospacedDigit().environment(\.colorScheme,.dark)
            ChartSurface(player:player,timeline:data,tuning:tuning,live:live)
        }
        .onChange(of:tuning) { preferences[data] = tuning }
    }
}

private struct ChartSurface: NSViewRepresentable {
    let player: AVPlayer
    let timeline: ChartTimeline
    let tuning: ChartTuning
    let live: ChartLive

    func makeNSView(context: Context) -> ChartCanvas { ChartCanvas() }
    func updateNSView(_ view: ChartCanvas, context: Context) {
        view.configure(player:player,timeline:timeline,tuning:tuning,live:live)
    }
    static func dismantleNSView(_ view: ChartCanvas, coordinator: ()) { view.stop() }
}

/// Only invalidate SwiftUI on tempo changes. Frames and seeks stay in AppKit.
final class ChartCanvas: NSView {
    static let background = NSColor(rgb:0x0c1019)
    private static let lanes = [NSColor(rgb:0x222639),NSColor(rgb:0x0c0f1c),NSColor(rgb:0x321b29)]
    private static let caps = [NSColor(rgb:0xe6edff), NSColor(rgb:0x447bff), NSColor(rgb:0xff3556), NSColor(rgb:0xff9525)]
    private static let lasers = [NSColor(rgb:0x21dfff),NSColor(rgb:0xff40c3)]
    private var source: AVPlayer?
    private var observer: Any?
    private var jumpObserver: NSObjectProtocol?
    private var timeline: ChartTimeline?
    private var tuning = ChartTuning(layout:"sp")
    private weak var live: ChartLive?
    private(set) var position = 0.0
    private var labels: [NSAttributedString] = []
    private var columns: [Int] = []
    var displayedLanes: [Int] { columns }
    private var slots = [Int](repeating:-1,count:16)
    private var tones: [Int] = []
    private var edges: [Double] = []
    override var isFlipped: Bool { true }
    override var isOpaque: Bool { true }

    func configure(player: AVPlayer, timeline: ChartTimeline, tuning: ChartTuning, live: ChartLive) {
        self.live = live
        if self.timeline !== timeline || self.tuning != tuning {
            self.timeline = timeline; self.tuning = tuning
            setAccessibilityLabel("\(tr("谱面预览")) · \(timeline.layout.uppercased()) · \(tr("音符")) \(timeline.notes.events.count)")
            columns = tuning.columns(timeline.layout)
            slots = [Int](repeating:-1,count:16)
            tones = []; edges = [0]; labels = []
            var total = 0.0
            for (index,lane) in columns.enumerated() {
                slots[lane] = index
                let scratch = !timeline.sdvx && (lane == 0 || lane == 15)
                let tone = timeline.sdvx ? 0 : scratch ? 2 : (index + (columns.first == 0 && index < 8 ? 1 : 0)) % 2
                tones.append(tone)
                total += [1.0,0.82,1.65][tone]
                edges.append(total)
                let key = timeline.sdvx ? ["A","B","C","D"][lane] : scratch ? "SC" : String(lane > 7 ? lane - 7 : lane)
                labels.append(label(key))
            }
            edges = edges.map { $0 / total }
            needsDisplay = true
            DispatchQueue.main.async { [weak self] in self?.tick() }
        }
        guard player !== source else { return }
        stop()
        source = player
        observer = player.addPeriodicTimeObserver(forInterval:CMTime(value:1,timescale:60), queue:.main) { [weak self] _ in
            self?.tick()
        }
        jumpObserver = NotificationCenter.default.addObserver(forName:.AVPlayerItemTimeJumped,object:nil,queue:.main) { [weak self] event in
            if let item = event.object as? AVPlayerItem, item === self?.source?.currentItem { self?.tick() }
        }
    }
    private func tick() {
        let time = source?.currentTime().seconds ?? 0
        let value = time.isFinite ? max(0,time) : 0
        if value != position { position = value; needsDisplay = true }
        if let segment = timeline?.segment(at:value), let live {
            if live.bpm != segment[2] { live.bpm = segment[2] }
            if live.scroll != segment[3]*60 { live.scroll = segment[3]*60 }
        }
    }
    func stop() {
        if let observer { source?.removeTimeObserver(observer) }
        if let jumpObserver { NotificationCenter.default.removeObserver(jumpObserver) }
        observer = nil; jumpObserver = nil; source = nil
    }
    private func label(_ value: String) -> NSAttributedString {
        NSAttributedString(string:value, attributes:[
            .font:NSFont.monospacedDigitSystemFont(ofSize:11,weight:.semibold),
            .foregroundColor:NSColor(white:0.94,alpha:1)])
    }
    override func draw(_ dirtyRect: NSRect) {
        Self.background.setFill(); bounds.fill()
        guard let data = timeline, let ctx = NSGraphicsContext.current?.cgContext,
              bounds.width >= 72, bounds.height >= 64 else { return }
        let sdvx = data.sdvx, dual = columns.count == 16
        let height = Double(bounds.height) - 24, cursor = height * (1 - Double(tuning.lift)/1000)
        let top = height * Double(tuning.top)/1000
        let bottom = cursor - height * Double(tuning.bottom)/1000
        let width = min(Double(bounds.width)-20, max(180,height * (sdvx ? 1.03 : 0.78)) * (dual ? 2 : 1))
        let center = Double(bounds.midX), left = center-width/2
        let beat = data.beat(at:position), span = (sdvx ? 8 : 174000.0/36000) / tuning.speed(data)
        let start = max(0,position-0.065), end = data.seconds(atBeat:beat + span)
        func y(_ t: Double) -> Double { cursor - height * (data.beat(at:t)-beat) / span }
        func project(_ x: Double, _ y: Double) -> Double {
            sdvx ? center + (x - center) * (1 - 0.53 * (cursor-y) / height) : x
        }
        func edge(_ i: Int) -> Double { left + edges[i] * width }
        func rect(_ color: NSColor, _ x: Double, _ y: Double, _ w: Double, _ h: Double, _ opacity: Double = 1) {
            guard w > 0, h > 0 else { return }
            ctx.setAlpha(opacity); ctx.setFillColor(color.cgColor)
            ctx.fill(CGRect(x:x,y:y,width:w,height:h))
        }
        func strip(_ color: NSColor, _ a: Double, _ b: Double, _ u: Double, _ v: Double, _ opacity: Double = 1) {
            guard v > u else { return }
            if !sdvx { rect(color,a,u,b-a,v-u,opacity); return }
            ctx.setAlpha(opacity); ctx.setFillColor(color.cgColor)
            ctx.move(to:CGPoint(x:project(a,u),y:u)); ctx.addLine(to:CGPoint(x:project(b,u),y:u))
            ctx.addLine(to:CGPoint(x:project(b,v),y:v)); ctx.addLine(to:CGPoint(x:project(a,v),y:v))
            ctx.closePath(); ctx.fillPath()
        }
        let line = sdvx ? Self.lasers[0] : Self.caps[2]
        for i in columns.indices {
            let shade = sdvx && (i == 1 || i == 2) ? 1 : tones[i]
            strip(Self.lanes[shade],edge(i),edge(i+1),0,cursor)
            if i > 0 { strip(.white,edge(i)-0.4,edge(i)+0.4,0,cursor,0.17) }
        }
        for side in 0...1 {
            let a = side == 0 ? left - 4 : left + width
            strip(.black,a,a+4,0,cursor)
            strip(sdvx ? Self.lasers[side] : .lightGray,a+0.5,a+3.5,0,cursor,0.82)
            strip(.white,a+1,a+2,0,cursor,0.7)
        }
        var active = 0
        ctx.saveGState()
        ctx.clip(to:CGRect(x:0,y:top,width:bounds.width,height:max(0,bottom-top)+(tuning.bottom == 0 ? 3 : 0)))
        var bar = lowerBound(data.bars.count) { data.bars[$0] >= position }
        while bar < data.bars.count, data.bars[bar] <= end {
            let row = y(data.bars[bar])
            strip(.white,left,left+width,row,row+1,0.42)
            bar += 1
        }
        let notes = data.notes.visible(from:start,to:end)
        let size = min(9,max(3.5,height*0.016))
        func drawNote(_ event: [Double], fx: Bool) {
            let lane = Int(event[2]), col = fx ? (lane-4)*2 : slots[lane]
            guard col >= 0 else { return }
            if event[0] <= position { active |= (fx ? 3 : 1) << col }
            let a = edge(col)+0.7, b = edge(col + (fx ? 2 : 1))-0.7
            let color = Self.caps[fx ? 3 : tones[col]]
            let head = min(cursor,y(event[0])), tail = y(event[1])
            if head < top-size || tail > bottom+size { return }
            let h = fx ? size*1.3 : size
            func cap(_ row: Double) {
                let u = row-h/2
                strip(.black,a,b,u-0.5,u+h+0.8)
                strip(color,a,b,u,u+h)
                strip(.white,a,b,u,u+1,0.92)
                strip(.white,a+1,b-1,u+1,u+h*0.48,0.3)
                strip(.black,a,b,u+h*0.74,u+h,0.26)
            }
            if event[1] > event[0] {
                let u = max(-size,tail)
                strip(color,a,b,u,head,event[0] <= position ? 0.78 : 0.47)
                strip(color,a,a+1.5,u,head); strip(color,b-1.5,b,u,head)
                if tail > -size { cap(tail) }
            }
            cap(head)
        }
        if sdvx {
            for note in notes where note[2] >= 4 && note[1] >= start { drawNote(note,fx:true) }
        }
        for note in notes where (!sdvx || note[2] < 4) && note[1] >= start { drawNote(note,fx:false) }
        if sdvx {
            ctx.setLineCap(.round)
            for segment in data.lasers.visible(from:start,to:end) where segment[1] >= position {
                let color = Self.lasers[Int(segment[2])]
                let a = y(segment[0]), b = y(segment[1])
                if a < top-6 || b > bottom+6 { continue }
                func point(_ row: Double, _ x: Double) -> CGPoint {
                    let p = a == b ? x : segment[3] + (segment[4]-segment[3]) * (row-a)/(b-a)
                    return CGPoint(x:project(left+4+(width-8)*p,row),y:row)
                }
                let p = point(min(cursor,a),segment[3]), q = point(max(-10,b),segment[4])
                let w = min(13,width*0.034)
                for (stroke,thickness,alpha) in [(color,w*1.9,0.32),(color,w,0.94),(NSColor.white,w*0.24,0.84)] {
                    ctx.setAlpha(alpha); ctx.setStrokeColor(stroke.cgColor); ctx.setLineWidth(thickness)
                    ctx.move(to:p); ctx.addLine(to:q); ctx.strokePath()
                }
            }
        }
        ctx.restoreGState()
        if dual { rect(.lightGray,center-1,0,2,cursor) }
        if top > 0 {
            strip(Self.background,left,left+width,0,top,0.97)
            strip(line,left,left+width,top-2,top)
        }
        if bottom < cursor {
            strip(Self.background,left,left+width,bottom,cursor,0.97)
            strip(line,left,left+width,bottom,bottom+2)
        }
        for i in columns.indices {
            let down = (active & (1 << i)) != 0
            let a = edge(i)+0.6, w = edge(i+1)-a-0.6
            let color = Self.caps[tones[i]]
            rect(color,a,cursor+3,w,19,down ? 0.81 : 0.18)
            rect(color,a,cursor+3,w,2,down ? 1 : 0.42)
            if down { rect(color,a,cursor-12,w,12,0.33) }
            let text = labels[i], size = text.size()
            ctx.setAlpha(1)
            if size.width <= w { text.draw(at:NSPoint(x:a+(w-Double(size.width))/2,y:cursor+6)) }
        }
        rect(line,left-4,cursor-4,width+8,8,0.23)
        rect(line,left-4,cursor-1.5,width+8,3)
        rect(.white,left-4,cursor-0.5,width+8,1,0.86)
        ctx.setAlpha(1)
    }
}

private extension NSColor {
    convenience init(rgb: Int) {
        self.init(srgbRed:Double(rgb >> 16)/255,green:Double((rgb >> 8) & 255)/255,blue:Double(rgb & 255)/255,alpha:1)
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
                AudioRatePicker(player:session.player)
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

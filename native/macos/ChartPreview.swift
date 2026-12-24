import AVKit
import SwiftUI
import Combine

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

func lowerBound(_ count: Int, _ matches: (Int) -> Bool) -> Int {
    var low = 0, high = count
    while low < high {
        let mid = (low + high) / 2
        if matches(mid) { high = mid } else { low = mid + 1 }
    }
    return low
}

struct ChartVisuals {
    var lane = 0.0, hud = 0.0, split = 0.0
    var tint: UInt32 = 0xffffffff, clear: UInt32 = 0

    // LaneY translates the backing plane along the highway, leaving all
    // playable objects in place. Return the edge in projected lane heights.
    func laneCut(far:Double, travel:Double, behind:Double) -> Double {
        let end = 1/travel
        let offset = abs(lane)*(end-behind)
        let z = max(behind,min(1,lane > 0 ? end-offset : behind+offset))
        return 1-z/(far+(1-far)*z)
    }
}
struct ChartCue: Decodable {
    let time: Double
    let name, value: String
    var description: String { String(format:"%d:%05.2f  ",Int(time/60),time.truncatingRemainder(dividingBy:60)) + name + "  " + value }
}

struct SDVXCameraView {
    var angle = 0.0, tilt = 0.0, deck = 0.0
    // Neutral projection of the 61 x 755 lane (see sdvx_camera.py).
    // DrawRangeEx advances by 480 units/beat and reserves 240 behind the rail.
    static let widthRatio = 0.782268514
    static let visibleBeats = (3640.0-240)/480
    static let pivot = 660.0/1920
    var far = 0.097928, width = 1.0, length = 1.0, travel = 1.0
}

final class ChartTimeline: Decodable {
    let layout: String
    let stage: SDVXStageCatalog?
    let iidx: IIDXCatalog?
    let maximumEX: Int
    var home: URL?
    weak var skinCore: Backend?
    let notes, lasers: ChartTrack
    let fxSounds: [Set<Double>]
    let laserStarts: [[Double]]
    let laserEnds: [[[Double]]]
    let vox: String?
    let chain: [Double]
    let bars, leadBars, tailBars: [Double]
    let playEnd: Double
    let clock: [[Double]]
    private let tempoChanges: [[Double]]
    func upcomingBPM(at seconds: Double) -> [Double]? {
        let i = lowerBound(tempoChanges.count) { tempoChanges[$0][0] > seconds }
        return i < tempoChanges.count && tempoChanges[i][0]-seconds <= 2 ? tempoChanges[i] : nil
    }
    private let camera, visuals, spins, blackouts: [[Double]]
    let hasImmersiveScene: Bool
    let effectBars: [Double]?
    let cues: [ChartCue]
    let reference: Double
    let normal: [Int]
    var sdvx: Bool { layout == "sdvx" }
    var modes: [ChartTuning.Mode] { sdvx ? [.lane,.direct] : [.normal,.floating,.classic] }
    var sides: [ChartTuning.Side] { layout == "dp" ? [.left,.both,.right] : [.left,.right] }

    private enum Key: String, CodingKey { case layout, stage, iidx, vox, notes, lasers, chain, fxSounds = "fx_sounds", laserStarts = "laser_starts", laserEnds = "laser_ends", leadBars = "lead_bars", tailBars = "tail_bars", playEnd = "play_end", bars, clock, reference, normal, camera, visuals, spins, blackouts, cues, effectBars = "effect_bars" }
    init(from decoder: Decoder) throws {
        let data = try decoder.container(keyedBy: Key.self)
        layout = try data.decode(String.self, forKey: .layout)
        stage = try data.decodeIfPresent(SDVXStageCatalog.self,forKey:.stage)
        iidx = try data.decodeIfPresent(IIDXCatalog.self,forKey:.iidx)
        notes = ChartTrack(try data.decode([[Double]].self, forKey: .notes))
        maximumEX = iidx == nil ? 0 : notes.events.reduce(0) { $0 + ($1[1] > $1[0] ? 4 : 2) }
        lasers = ChartTrack(try data.decode([[Double]].self, forKey: .lasers))
        vox = try data.decodeIfPresent(String.self,forKey:.vox)
        chain = try data.decodeIfPresent([Double].self,forKey:.chain) ?? []
        fxSounds = try data.decodeIfPresent([Set<Double>].self,forKey:.fxSounds) ?? []
        laserEnds = try data.decodeIfPresent([[[Double]]].self,forKey:.laserEnds) ?? []
        laserStarts = try data.decodeIfPresent([[Double]].self,forKey:.laserStarts) ?? []
        bars = try data.decode([Double].self, forKey: .bars)
        playEnd = try data.decodeIfPresent(Double.self,forKey:.playEnd) ?? 0
        leadBars = try data.decodeIfPresent([Double].self,forKey:.leadBars) ?? []
        tailBars = try data.decodeIfPresent([Double].self,forKey:.tailBars) ?? []
        clock = try data.decode([[Double]].self, forKey: .clock)
        tempoChanges = zip(clock,clock.dropFirst()).compactMap { abs($0[2]-$1[2]) > 0.0001 ? $1 : nil }
        camera = try data.decodeIfPresent([[Double]].self, forKey:.camera) ?? []
        visuals = try data.decodeIfPresent([[Double]].self, forKey:.visuals) ?? []
        spins = try data.decodeIfPresent([[Double]].self, forKey:.spins) ?? []
        blackouts = try data.decodeIfPresent([[Double]].self, forKey:.blackouts) ?? []
        hasImmersiveScene = visuals.contains { $0[2] != 0 }
        effectBars = try data.decodeIfPresent([Double].self, forKey:.effectBars)
        cues = try data.decodeIfPresent([ChartCue].self, forKey:.cues) ?? []
        reference = try data.decode(Double.self, forKey: .reference)
        normal = try data.decode([Int].self, forKey: .normal)
    }
    // The core splits slopes at every tempo or scroll change. Clip in song
    // time before perspective division. A projected off-screen endpoint can
    // have negative depth and pull a long diagonal across the opposite rail.
    static func visibleLaser(_ s: [Double], from near: Double, to far: Double)
        -> (start: Double, end: Double, x0: Double, x1: Double) {
        let a = s[0], b = s[1], x = s[3], y = s[4]
        guard b > a, x != y, a < near || b > far else { return (a,b,x,y) }
        let lo = min(b,max(a,near)), hi = max(lo,min(b,far))
        let slope = (y-x)/(b-a)
        return (lo,hi, x+(lo-a)*slope, y-(b-hi)*slope)
    }
    // Keep projecting just beyond the far edge so the plate and a leading
    // slam can cross it continuously. The beam surface clips at row zero.
    static func approachRow(_ progress: Double, height: Double, far: Double) -> Double {
        height*far*progress / max(0.001,1-(1-far)*progress)
    }
    // Project both ends of the 0.1-lane start plate up to the camera pole.
    static func laserTip(row: Double, height: Double, far: Double, radius: Double) -> (length: Double, half: Double) {
        let d = max(0.001,far+(1-far)*row/height)
        let projected = 0.1*height*d*d / max(0.001,far-0.1*(1-far)*d)
        let length = min(2*radius*d,projected)
        // A leading stub reaches 2.45 half-turns. Bound its projected
        // length too, especially when the lens looks back along the lane.
        let stub = 0.1225*height*d*d / max(0.001,far-0.1225*(1-far)*d)
        return (length,min(radius*d*0.825,length/2,stub/2.45))
    }
    // A held laser alternates ON and LP every 50 ms across the whole chain.
    // Phase-lock to chart time for deterministic pause, seek and movie frames.
    static func heldLaser(at time: Double, missed: Bool) -> String {
        if missed { return "miss" }
        return (max(0,time)*20+1e-8).truncatingRemainder(dividingBy:2) < 1 ? "on" : "lp"
    }
    static func number(_ bpm: Double) -> String { String(format:"%.5g",bpm) }
    func segment(at seconds: Double) -> [Double] {
        clock[max(0,lowerBound(clock.count) { clock[$0][0] > seconds } - 1)]
    }
    func beat(at seconds: Double) -> Double {
        let s = segment(at:seconds)
        if seconds < 0 && s[3] == 0 { return seconds*s[2]/60 }
        return s[1] + (seconds - s[0]) * s[3]
    }
    private func sample(_ path: [[Double]], at time: Double) -> (a: [Double], b: [Double], weight: Double) {
        let i = max(0,lowerBound(path.count) { path[$0][0] > time } - 1)
        let a = path[i], b = path[min(i+1,path.count-1)]
        return (a,b,min(1,max(0,(time-a[0])/max(0.000001,b[0]-a[0]))))
    }
    // A roll is relative to automatic tilt. Sample it in song time so pause,
    // scrubbing and variable playback speed have identical endpoints.
    private func turn(at time:Double, run:SDVXRun?) -> (lane:Double,deck:Double) {
        let i = lowerBound(spins.count) { spins[$0][0] > time } - 1
        guard i >= 0 else { return (0,0) }
        let e = spins[i], t = (time-e[0])/e[1], turns = e[3]
        guard t < 1, run?.missed(Int(e[2]),at:e[0]) != true else { return (0,0) }
        let sign = turns < 0 ? -1.0 : 1.0
        // A constant-speed turn is followed by a damped return. The console
        // has its own short kick and oscillation, even on triple turns.
        let attack = min(1,20*t)
        let deck = sign*36*attack*attack*(3-2*attack)*(1-t)*cos(3 * .pi*t*t)
        if abs(turns) < 1 {
            return (sign*80*sin(2.1 * .pi*t)*(1-t),deck)
        }
        let pivot = abs(turns) == 3 ? 0.75 : 3.0/7
        if t < pivot { return (360*turns*t/pivot,deck) }
        let u = (t-pivot)/(1-pivot)
        return (sign*30*sin(1.4 * .pi*u)*(1-u),deck)
    }
    func laneFade(at time:Double) -> Double {
        for w in blackouts where time >= w[0] && time < w[3] {
            return max(0,(w[1]-time)/(w[1]-w[0]),(time-w[2])/(w[3]-w[2]))
        }
        return 1
    }
    func view(at time: Double, motion: Bool, run: SDVXRun? = nil) -> SDVXCameraView {
        guard motion else { return SDVXCameraView() }
        let roll = turn(at:time,run:run)
        let radians = Double.pi/180
        var view = SDVXCameraView(angle:roll.lane*radians,deck:roll.deck*radians)
        if !camera.isEmpty {
            let (a,b,p) = sample(camera,at:time)
            if a.count >= 6 && b.count >= 6 {
                func value(_ i: Int) -> Double { a[i]+p*(b[i]-a[i]) }
                view.angle += value(1)*radians
                view.tilt = value(2)*radians
                view.deck += view.tilt
                view.far = value(3); view.width = value(4); view.length = value(5)
                if a.count > 6 && b.count > 6 { view.travel = value(6) }
            }
        }
        return view
    }
    func effects(at time: Double, enabled: Bool) -> ChartVisuals {
        guard enabled, !visuals.isEmpty else { return ChartVisuals() }
        let (a,b,p) = sample(visuals,at:time)
        func value(_ i: Int) -> Double { a[i]+p*(b[i]-a[i]) }
        return ChartVisuals(lane:value(1),hud:value(2),split:value(3),tint:UInt32(a[4]),clear:UInt32(a[5]))
    }
    // Use the last segment for duplicate beats on either side of a STOP.
    func seconds(atBeat beat: Double) -> Double {
        let s = clock[max(0,lowerBound(clock.count) { clock[$0][1] > beat } - 1)]
        if beat < 0 && s[3] == 0 { return beat*60/s[2] }
        return s[3] > 0 ? s[0] + (beat - s[1]) / s[3] : .infinity
    }
}

struct ChartPreview: View {
    let player: AVPlayer
    let timeline: ChartTimeline?
    let error: String
    var preferences = ChartPreferences()
    var movieSource: ChartMovieSource?
    var picture: SongPreviewImage?

    var body: some View {
        ZStack {
            Color(nsColor:ChartCanvas.background)
            if let timeline {
                ChartHighway(player:player,data:timeline,preferences:preferences,movieSource:movieSource,picture:picture).id(ObjectIdentifier(timeline))
            } else if !error.isEmpty {
                Text(tr(error)).foregroundStyle(.white).padding()
            } else {
                ProgressView(tr("正在读取谱面…")).controlSize(.small).environment(\.colorScheme, .dark)
            }
        }.clipShape(RoundedRectangle(cornerRadius:7)).frame(minHeight:112)
    }
}

struct ChartHighway: View {
    let player: AVPlayer
    let data: ChartTimeline
    let preferences: ChartPreferences
    private var tuning: ChartTuning { live.tuning }
    @StateObject private var live: ChartLive
    @State private var configuring = false
    @State private var exporting = false
    @AppStorage("iidxSettingsCollapsed") private var folded = false
    private var studio: SongStudio? {
        guard case let .song(song) = movieSource else { return nil }
        return song
    }
    let movieSource: ChartMovieSource?
    let picture: SongPreviewImage?
    @State private var skin: SDVXSkin?
    private var activeSkin: SDVXSkin? {
        guard let skin, IIDXPlayfield.available(skin,tuning) else { return nil }
        return skin
    }
    @State private var loading = false
    @State private var unavailable = false
    init(player: AVPlayer, data: ChartTimeline, preferences: ChartPreferences, movieSource: ChartMovieSource?, picture: SongPreviewImage?) {
        self.picture = picture
        self.movieSource = movieSource
        self.player = player; self.data = data; self.preferences = preferences
        _live = StateObject(wrappedValue:ChartLive(data.clock[0][2],tuning:preferences[data]))
    }
    private var display: some View {
        VStack(spacing:0) {
            HStack(spacing:6) {
                if let studio {
                    Button { studio.showChart = false } label: { Image(systemName:"chevron.backward") }
                        .help(tr("关闭谱面预览")).accessibilityIdentifier("iidx.close")
                }
                if !data.sdvx {
                    Menu {
                        Picker(tr("侧别"),selection:live.binding.side) {
                            ForEach(data.sides,id:\.self) { Text(verbatim:$0.rawValue).tag($0) }
                        }
                    } label: { Text(verbatim:tuning.side.rawValue) }
                    .menuStyle(.borderlessButton).fixedSize().help(tr("侧别"))
                }
                Text(verbatim:"\(ChartTimeline.number(live.bpm)) BPM")
                    .lineLimit(1).minimumScaleFactor(0.7).foregroundStyle(.secondary)
                Spacer(minLength:0)
                if let catalog = data.iidx {
                    if loading { ProgressView().controlSize(.small) }
                    Menu {
                        IIDXThemePicker(catalog:catalog,slot:live.binding.iidxStyle.slot)
                    } label: {
                        Image(systemName:unavailable || (skin != nil && activeSkin == nil) ? "exclamationmark.triangle" : "gamecontroller")
                    }
                    .menuStyle(.borderlessButton).fixedSize().help(tr("游戏界面"))
                }
                if let studio {
                    Menu {
                        Button(tr("导出谱面预览…")) { exporting = true }
                        Button(tr("音频/视频导出…")) {
                            player.pause()
                            studio.model.showSongExport = true
                        }
                    } label: { Image(systemName:"square.and.arrow.up") }
                    .menuStyle(.borderlessButton).fixedSize().disabled(studio.busy)
                    .accessibilityIdentifier("chart.export").help(tr("导出"))
                    .sheet(isPresented:$exporting) {
                        ChartMovieSheet(source:.song(studio),player:player,data:data,tuning:tuning)
                    }
                } else if let movieSource {
                    ChartMovieButton(source:movieSource,player:player,data:data,tuning:tuning)
                }
                Button {
                    if studio != nil { folded.toggle() } else { configuring.toggle() }
                } label: {
                    ChartReadout(data:data,live:live)
                }
                .accessibilityIdentifier("chart.settings")
                .help(tr(studio == nil ? "谱面设置" : folded ? "展开设置" : "收起设置"))
                .popover(isPresented:$configuring) { ChartOptions(data:data,live:live) }
            }
            .padding(.horizontal,9).frame(height:34).font(.system(size:11,weight:.semibold))
            .controlSize(.small).monospacedDigit().environment(\.colorScheme,.dark)
            HStack(spacing:8) {
                if activeSkin == nil, let picture { SongPicture(image:picture) }
                ChartSurface(player:player,timeline:data,tuning:tuning,live:live,iidxSkin:activeSkin,picture:picture)
            }
        }
    }

    // Leave the transport and canvas mounted when folding or resizing the lower pane.
    static func settingsHeight(_ size: CGSize) -> CGFloat {
        let spare = size.height - size.width * 9/16 - 82
        let minimum = min(212, size.height * 0.30)
        return max(0, min(size.height - 208, size.height * 0.52, max(minimum, spare)))
    }

    var body: some View {
        Group {
            if let studio {
                GeometryReader { area in
                    VStack(spacing:0) {
                        display.frame(maxWidth:.infinity,maxHeight:.infinity)
                            .background(Color(nsColor:ChartCanvas.background))
                        NativeMediaPlayer(player:player).frame(height:48)
                        if !folded {
                            Divider()
                            ChartOptions(data:data,live:live,workspace:studio)
                                .frame(height:Self.settingsHeight(area.size))
                        }
                    }
                }
            } else { display }
        }
        .task(id:tuning.iidxStyle) {
            unavailable = false
            loading = false
            guard let catalog = data.iidx, let core = data.skinCore, tuning.iidxStyle.slot != "off" else {
                skin = nil
                return
            }
            loading = true
            let loaded = try? await catalog.load(tuning.iidxStyle, backend:core)
            guard !Task.isCancelled else { return }
            skin = loaded
            unavailable = loaded == nil
            loading = false
        }
        .onReceive(live.changes) { preferences[data] = $0 }
    }
}

/// The whole detail column is available for the chart and transport. Settings
/// are a sibling of both so they can use the full window height independently.
struct SDVXWorkspace: View {
    @ObservedObject var studio: SongStudio
    let data: ChartTimeline
    @StateObject private var live: ChartLive
    @StateObject private var stage = SDVXStagePlayer()
    @State private var configuring = false
    @State private var overChart = false
    @State private var exporting = false
    @AppStorage("sdvxSettingsCollapsed") private var folded = false
    init(studio: SongStudio,data: ChartTimeline) {
        self.studio = studio; self.data = data
        _live = StateObject(wrappedValue:ChartLive(data.clock[0][2],tuning:studio.chartPreferences[data]))
    }

    private var settings: some View {
        ScrollView {
            VStack(alignment:.leading,spacing:0) {
                VStack(alignment:.leading,spacing:9) {
                    HStack {
                        Text(tr("完整乐曲预览")).font(.headline)
                        Spacer()
                        Menu {
                            Button(tr("导出谱面预览…")) { exporting = true }
                            Button(tr("音频/视频导出…")) {
                                stage.hud.transport.setPaused(true)
                                studio.player.pause()
                                studio.model.showSongExport = true
                            }
                        } label: { Image(systemName:"square.and.arrow.up") }
                        .menuStyle(.borderlessButton).fixedSize().disabled(studio.busy)
                        .accessibilityIdentifier("chart.export").help(tr("导出"))
                    }
                    HStack {
                        Picker(tr("谱面"),selection:$studio.chart) {
                            ForEach(studio.info?.charts ?? []) { Text(tr($0.name)).tag($0.id) }
                        }.labelsHidden()
                        Button { studio.choose("chart") } label: { Image(systemName:"folder") }.help(tr("选择谱面…"))
                    }.disabled(studio.busy)
                    HStack {
                        Toggle(tr("谱面预览"),isOn:$studio.showChart).fixedSize()
                            .accessibilityIdentifier("sdvx.preview")
                        Spacer()
                        Toggle(tr("循环"),isOn:Binding(get:{ studio.model.loop },set:{ studio.model.loop = $0 })).fixedSize()
                    }
                    HStack {
                        Text(tr("播放速度"))
                        Spacer()
                        AudioRatePicker(player:studio.player)
                    }
                    if studio.busy {
                        HStack {
                            ProgressView().controlSize(.mini)
                            Text(tr(studio.status)).lineLimit(1).font(.caption)
                            Spacer()
                            Button(tr("取消处理"),action:studio.cancel)
                        }
                    }
                }.controlSize(.small).padding(12)
                Divider()
                SDVXProfileOptions(live:live,panel:stage.hud.profile).padding(12)
                Divider()
                if !stage.gauges.isEmpty {
                    SDVXGaugeOptions(live:live,names:stage.gauges).padding(12)
                    Divider()
                }
                ChartOptions(data:data,live:live,compact:true,audioFX:$studio.sdvxEffects,isBusy:studio.busy)
            }
        }.background(Color(nsColor:.controlBackgroundColor)).accessibilityIdentifier("chart.sidebar")
    }
    var body: some View {
        GeometryReader { proxy in
            let wide = proxy.size.width >= 452
            let sidebar = wide && !folded
            let panel = min(268,max(216,proxy.size.width-(proxy.size.height-46)*9/16))
            HStack(spacing:0) {
                VStack(spacing:0) {
                    ChartSurface(player:studio.player,timeline:data,tuning:live.tuning,live:live,stage:stage)
                        .frame(maxWidth:.infinity,maxHeight:.infinity)
                        .overlay(alignment:.top) {
                            HStack(spacing:6) {
                                Button { studio.showChart = false } label: { Image(systemName:"chevron.backward") }
                                    .help(tr("关闭谱面预览")).accessibilityIdentifier("song.chart")
                                Text(verbatim:ChartTimeline.number(live.bpm)+" BPM").lineLimit(1).minimumScaleFactor(0.7)
                                Spacer(minLength:0)
                                if stage.loading { ProgressView().controlSize(.mini).help(tr("正在加载场景…")) }
                                if !stage.warning.isEmpty { Image(systemName:"exclamationmark.triangle").foregroundStyle(.yellow).help(stage.warning) }
                                Button {
                                    if wide { folded.toggle() } else { configuring.toggle() }
                                } label: { ChartReadout(data:data,live:live) }
                                .accessibilityIdentifier("chart.settings").help(tr(sidebar ? "收起设置" : "展开设置"))
                                .popover(isPresented:$configuring) { settings.frame(width:258,height:480) }
                            }
                            .padding(.horizontal,9).frame(height:32).background(.black.opacity(0.42))
                            .font(.system(size:11,weight:.semibold)).monospacedDigit().controlSize(.small)
                            .environment(\.colorScheme,.dark).foregroundStyle(.white)
                            .opacity(overChart || !sidebar || stage.loading || !stage.warning.isEmpty ? 1 : 0)
                        }
                        .onHover { overChart = $0 }
                    SDVXPlaybackBar(player:studio.player,clip:stage.hud.transport,skip:stage.hud.skipClip)
                        .frame(height:46).environment(\.colorScheme,.dark)
                }
                .background(Color(nsColor:ChartCanvas.background))
                .frame(maxWidth:.infinity)
                if sidebar {
                    Divider()
                    settings.frame(width:panel)
                }
            }
        }
        .onReceive(NotificationCenter.default.publisher(for:.AVPlayerItemDidPlayToEndTime)) { [studio] event in
            guard let item = event.object as? AVPlayerItem, item === studio.player.currentItem else { return }
            stage.hud.end(studio.player,display:live.tuning.display) { [weak studio, weak item] in
                guard let studio, let item, studio.model.loop, studio.player.currentItem === item else { return }
                studio.player.seek(to:.zero)
                studio.player.play()
            }
        }
        .sheet(isPresented:$exporting) {
            ChartMovieSheet(source:.song(studio),player:studio.player,data:data,tuning:live.tuning)
        }
        .onAppear {
            studio.clipTransport = stage.hud.transport
            studio.syncAudioRun(live.tuning.display)
        }
        .onDisappear {
            if studio.clipTransport === stage.hud.transport { studio.clipTransport = nil }
        }
        .onReceive(live.changes) {
            studio.chartPreferences[data] = $0
            studio.syncAudioRun($0.display)
        }
    }
}

private struct ChartReadout: View {
    let data: ChartTimeline
    @ObservedObject var live: ChartLive
    @State private var value: ChartTuning?
    var body: some View {
        let tuning = value ?? live.tuning
        HStack(spacing:6) {
            let n = tuning.readout(data,bpm:data.sdvx ? live.scroll : live.bpm)
            Text(verbatim:tuning.mode == .normal ? "NHS \(tuning.normalLevel)" :
                String(format:"%@ %.2f",data.sdvx ? "HS" : tuning.mode.rawValue,tuning.speed(data)))
            Text(verbatim:live.scroll == 0 ? "STOP" : data.sdvx ? String(format:"LS %.2f",n) : String(format:"%.0f",n))
                .foregroundStyle(data.sdvx ? .cyan : .green)
            Image(systemName:"slider.horizontal.3")
        }.lineLimit(1).minimumScaleFactor(0.72).padding(.vertical,2)
        .onReceive(live.changes) { value = $0 }
    }
}

private struct ChartSurface: NSViewRepresentable {
    let player: AVPlayer
    let timeline: ChartTimeline
    let tuning: ChartTuning
    let live: ChartLive
    var stage: SDVXStagePlayer?
    var iidxSkin: SDVXSkin?
    var picture: SongPreviewImage?

    func makeNSView(context: Context) -> ChartCanvas { ChartCanvas() }
    func updateNSView(_ view: ChartCanvas, context: Context) {
        view.configure(player:player,timeline:timeline,tuning:tuning,live:live,stage:stage)
        view.setIIDX(iidxSkin,picture:picture)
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
    private var clock: CADisplayLink?
    private var rateObserver: NSKeyValueObservation?
    private var mediaClock: Any?
    private var lastTick = 0.0
    private var dirtySettings = false
    private var jumpObserver: NSObjectProtocol?
    private var timeline: ChartTimeline?
    private var tuning = ChartTuning(layout:"sp")
    private(set) weak var live: ChartLive?
    private(set) var stage: SDVXStagePlayer?
    var isAdvancing: Bool { clock?.isPaused == false }
    private var tuningObserver: AnyCancellable?
    private(set) var position = 0.0
    private(set) var scenePosition = 0.0
    #if LAYOUT_TEST
    private(set) var presentedFrames = 0
    var recordDraw: ((Double,Double) -> Void)?
    #endif
    private var labels: [NSAttributedString] = []
    // Build the strips in lane coordinates. Clipping adjacent pieces against
    // the tilted horizon independently leaves a hairline on every VOX tick.
    // Reuse one bitmap and apply the camera only to the final image.
    private var laserPlane: CGContext?
    private static let laserHalfWidth = 0.0925
    private func beginLasers(in target: CGContext, center: Double, width: Double, height: Double)
        -> (context: CGContext, rect: CGRect)? {
        let transform = target.ctm
        let scale = min(3, max(1, hypot(transform.a, transform.b)), 4096/(max(width,height)+4))
        let w = Int(ceil((width+4)*scale/64))*64
        let h = Int(ceil((height+4)*scale/64))*64
        guard w > 0, h > 0, w <= 4096, h <= 4096 else { return nil }
        if laserPlane?.width != w || laserPlane?.height != h {
            laserPlane = CGContext(data:nil,width:w,height:h,bitsPerComponent:8,bytesPerRow:w*4,
                space:CGColorSpace(name:CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB(),
                bitmapInfo:CGImageAlphaInfo.premultipliedFirst.rawValue |
                    CGBitmapInfo.byteOrder32Little.rawValue)
        }
        guard let plane = laserPlane else { return nil }
        let rect = CGRect(x:center-Double(w)/(2*scale),y:0,width:Double(w)/scale,height:Double(h)/scale)
        plane.saveGState()
        plane.translateBy(x:0,y:CGFloat(h))
        plane.scaleBy(x:scale,y:-scale)
        plane.translateBy(x:-rect.minX,y:0)
        plane.clear(rect)
        plane.setAllowsAntialiasing(false)
        plane.interpolationQuality = .low
        return (plane,rect)
    }
    private var trackLabel: NSAttributedString?
    private var duration = 0.0
    private var columns: [Int] = []
    var displayedLanes: [Int] { columns }
    private var slots = [Int](repeating:-1,count:16)
    private var tones: [Int] = []
    private var edges: [Double] = []
    override var isFlipped: Bool { true }
    override var isOpaque: Bool { true }

    private var iidxField: IIDXPlayfield?
    private weak var iidxMovie: SongPreviewImage?
    private var pictureObserver: AnyCancellable?
    func setIIDX(_ skin: SDVXSkin?, picture: SongPreviewImage? = nil) {
        if iidxField?.skin !== skin || (skin != nil && iidxField?.data !== timeline) {
            iidxField = skin.flatMap { atlas in timeline.map { IIDXPlayfield(atlas,$0) } }
            iidxField?.moveGraph(tuning.iidxGraphInside,animated:false)
            needsDisplay = true
        }
        let movie = skin == nil ? nil : picture
        if iidxMovie !== movie {
            iidxMovie = movie
            pictureObserver = movie?.$frame.sink { [weak self] _ in self?.needsDisplay = true }
            needsDisplay = true
        }
    }
    private var exportLead: Double?
    func selectMovieFrame(time:Double, sceneTime:Double, lead:Double, length:Double) {
        position = time
        scenePosition = sceneTime
        exportLead = lead
        duration = length
    }

    func configure(player: AVPlayer?, timeline: ChartTimeline, tuning: ChartTuning, live: ChartLive, stage: SDVXStagePlayer? = nil) {
        if live !== self.live {
            self.live = live
            tuningObserver = live.changes.sink { [weak self] value in
                guard let self else { return }
                if self.tuning.side == value.side && self.tuning.left == value.left && self.tuning.right == value.right {
                    self.tuning = value
                    self.dirtySettings = true
                    if self.clock?.isPaused != false { self.tick() }
                }
            }
        }
        let newChart = self.timeline !== timeline
        let columnsChanged = newChart || self.tuning.side != tuning.side ||
            self.tuning.left != tuning.left || self.tuning.right != tuning.right
        let changed = newChart || self.tuning != tuning
        self.timeline = timeline
        if newChart {
            duration = 0
            trackLabel = timeline.stage.map { label($0.title) }
        }
        self.tuning = tuning
        if columnsChanged {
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
        }
        if changed { dirtySettings = true }
        if let player, player !== source {
            stop()
            source = player
            // macOS suspends a view's display link when the window is covered.
            // Keep media time and cue changes current without drawing twice.
            mediaClock = player.addPeriodicTimeObserver(forInterval:CMTime(value:1,timescale:24),queue:.main) {
                [weak self,weak player] _ in
                guard let self, player === self.source, player?.rate != 0,
                      CACurrentMediaTime()-self.lastTick > 0.035 else { return }
                self.tick()
            }
            rateObserver = player.observe(\.timeControlStatus, options:[.initial,.new]) { [weak self] _,_ in
                DispatchQueue.main.async { self?.updateClock() }
            }
            jumpObserver = NotificationCenter.default.addObserver(forName:.AVPlayerItemTimeJumped,object:nil,queue:.main) { [weak self] event in
                if let item = event.object as? AVPlayerItem, item === self?.source?.currentItem { self?.tick() }
            }
        }
        if self.stage !== stage { self.stage?.stop(); self.stage = stage }
        stage?.configure(self,data:timeline,tuning:tuning,offline:player == nil)
        if player == nil { return }
        if newChart || (changed && clock?.isPaused != false) {
            DispatchQueue.main.async { [weak self] in self?.tick() }
        }
    }

    override func viewDidMoveToWindow() {
        super.viewDidMoveToWindow()
        clock?.invalidate()
        clock = nil
        updateClock()
    }

    // AVPlayer's periodic callbacks run in media time. Drive redraws at the
    // screen's cadence even at half speed or while a slider is tracking.
    private func updateClock() {
        guard window != nil, source != nil else { return }
        if clock == nil {
            let link = displayLink(target:self,selector:#selector(tick))
            let hz = Float(max(30, min(120, window?.screen?.maximumFramesPerSecond ?? 60)))
            link.preferredFrameRateRange = CAFrameRateRange(minimum:min(hz,60),maximum:hz,preferred:hz)
            link.isPaused = true
            link.add(to:.main,forMode:.common)
            clock = link
        }
        syncPlaybackClock()
        tick()
    }

    func syncPlaybackClock() {
        clock?.isPaused = source?.timeControlStatus != .playing && stage?.hud.transport.scrolling != true && iidxField?.sliding != true
        needsDisplay = true
    }

    @objc private func tick() {
        guard let source else { return }
        lastTick = CACurrentMediaTime()
        let time = source.currentTime().seconds
        let value = time.isFinite ? max(0,time) : 0
        let wasSliding = iidxField?.sliding == true
        if let iidxField {
            iidxField.moveGraph(tuning.iidxGraphInside,animated:tuning.side != .both)
            if wasSliding != iidxField.sliding || (clock?.isPaused == false && !iidxField.sliding && source.rate == 0) {
                syncPlaybackClock()
            }
        }
        if value != position || dirtySettings || stage?.hud.transport.scrolling == true || iidxField?.sliding == true {
            position = value
            dirtySettings = false
            needsDisplay = true
        }
        if stage != nil || timeline?.iidx != nil, duration == 0, let length = source.currentItem?.duration.seconds, length.isFinite {
            duration = length
        }
        stage?.hud.update(source,at:value,enabled:tuning.display.ready,display:tuning.display,duration:duration,playEnd:timeline?.playEnd ?? 0)
        scenePosition = stage?.hud.transport.sceneTime(value,rate:Double(source.defaultRate)) ?? value
        stage?.update(scenePosition,visuals:tuning.chartVisuals,scale:tuning.actorSize/100,offset:tuning.actorOffset/100)
        if let segment = timeline?.segment(at:value), let live {
            if live.bpm != segment[2] { live.bpm = segment[2] }
            if live.scroll != segment[3]*60 { live.scroll = segment[3]*60 }
        }
    }
    func stop() {
        stage?.stop(); stage = nil
        clock?.invalidate()
        clock = nil
        rateObserver = nil
        if let mediaClock { source?.removeTimeObserver(mediaClock) }
        mediaClock = nil
        if let jumpObserver { NotificationCenter.default.removeObserver(jumpObserver) }
        jumpObserver = nil; source = nil
    }
    private func label(_ value: String) -> NSAttributedString {
        NSAttributedString(string:value, attributes:[
            .font:NSFont.monospacedDigitSystemFont(ofSize:11,weight:.semibold),
            .foregroundColor:NSColor(white:0.94,alpha:1)])
    }
    var portraitRect: CGRect {
        let w = min(bounds.width,bounds.height*9/16)
        let h = min(bounds.height,w*16/9)
        return CGRect(x:bounds.midX-w/2,y:bounds.midY-h/2,width:w,height:h)
    }
    override func draw(_ dirtyRect: NSRect) {
        Self.background.setFill(); bounds.fill()
        guard let data = timeline, let destination = NSGraphicsContext.current?.cgContext,
              bounds.width >= 72, bounds.height >= 64 else { return }
        var ctx = destination
        #if LAYOUT_TEST
        presentedFrames += 1
        let drawStart = CACurrentMediaTime()
        defer { recordDraw?(position,CACurrentMediaTime()-drawStart) }
        #endif
        if let iidxField {
            iidxField.draw(ctx, bounds, time:position, duration:duration, tuning:tuning,
                           columns:columns, slots:slots, picture:iidxMovie?.frame)
            return
        }
        let sdvx = data.sdvx, dual = columns.count == 16
        let skin = stage?.skin
        let run = stage?.hud.performance.run
        func missed(_ lane:Int, _ time:Double) -> Bool {
            sdvx && run?.missed(lane,at:time) == true
        }
        let deck = stage?.hasDeck == true
        let portrait = portraitRect
        let field = portrait.offsetBy(dx:0,dy:-portrait.minY)
        let stageWidth = field.width, stageHeight = field.height
        ctx.saveGState()
        defer { destination.restoreGState() }
        if sdvx { ctx.translateBy(x:0,y:portrait.minY) }
        func texture(_ image: CGImage, _ rect: CGRect, opacity: CGFloat = 1) {
            guard rect.width > 0, rect.height > 0 else { return }
            ctx.saveGState()
            ctx.setAlpha(opacity)
            ctx.translateBy(x:rect.minX,y:rect.maxY)
            ctx.scaleBy(x:1,y:-1)
            ctx.draw(image,in:CGRect(origin:.zero,size:rect.size))
            ctx.restoreGState()
        }
        // Scroll into chart time zero while the ready overlay is running.
        // The audio player and its scrubber stay parked at the first sample.
        let remaining = exportLead ?? stage?.hud.transport.introRemaining ?? 0
        let position = remaining > 0 ? -remaining : scenePosition
        let view = data.view(at:position,motion:tuning.trackMotion,run:run)
        let effects = sdvx && tuning.chartVisuals
        let fx = data.effects(at:position,enabled:effects)
        let hudShift = tuning.display.immersive ? fx.hud : 0
        var laneAlpha = effects ? data.laneFade(at:position) : 1
        // At an edge-on view the plane collapses. Keep a finite working
        // surface for clipping, while the console stays at the rail.
        laneAlpha *= min(1,abs(view.length)/0.10)
        // The console's transparent top lip sits behind the judgement line.
        let rail = stageHeight*tuning.trackPosition/100
        let laneHeight = stageHeight*tuning.trackLength/100
        let entrance = min(1,remaining/1.35)
        let spanY = laneHeight * max(0.10,abs(view.length)) * (1-0.14*entrance*entrance)
        let horizon = rail-spanY
        let hudHorizon = max(0,rail-laneHeight)
        if sdvx {
            ctx.interpolationQuality = .medium
            ctx.saveGState()
            ctx.clip(to:field)
            let sceneWidth = stageHeight*9/16
            let scene = CGRect(x:field.midX-sceneWidth/2,y:0,width:sceneWidth,height:stageHeight)
            let brightness = tuning.display.immersive ? 1 : 1-0.4*min(1,max(0,-fx.hud))
            stage?.picture?.draw(in:scene,from:.zero,operation:.sourceOver,fraction:brightness,respectFlipped:true,hints:nil)
            if tuning.display.hud, stage?.hud.atlas == nil, let cap = skin?["gamehud_top"], stage?.displayedVersion != 5 {
                let h = min(hudHorizon,stageWidth*Double(cap.height)/Double(cap.width))
                texture(cap,CGRect(x:field.minX,y:0,width:stageWidth,height:h))
                if let logo = skin?["gamehud_top_logo"], h > 45 {
                    let w = min(stageWidth,(h-26)*5.36)
                    texture(logo,CGRect(x:field.midX-w/2,y:27,width:w,height:w/5.36))
                }
            }
            if tuning.display.hud, stage?.hud.atlas == nil, tuning.display.information, stage?.displayedVersion == 6, let bar = skin?["hud_info_base"], let trackLabel, hudHorizon > stageHeight*0.17 {
                // Both editions use a 1002 × 62 frame on a 1080-wide canvas.
                // Draw the progress behind its transparent slot, then the text
                // inside the black nameplate to the right of its gold dash.
                let unit = stageWidth/1080
                let row = CGRect(x:field.minX+72*unit,y:stageHeight*0.128,width:1002*unit,height:62*unit)
                let slot = CGRect(x:row.minX+162*unit,y:row.minY+42*unit,width:628*unit,height:10*unit)
                ctx.setFillColor(CGColor(gray:0.035,alpha:1)); ctx.fill(slot)
                if let fill = skin?["hud_time_bar"], duration > 0 {
                    ctx.saveGState()
                    ctx.clip(to:CGRect(x:slot.minX,y:slot.minY,width:slot.width*min(1,position/duration),height:slot.height))
                    texture(fill,slot)
                    ctx.restoreGState()
                }
                texture(bar,row)
                let name = CGRect(x:row.minX+326*unit,y:row.minY+10*unit,width:562*unit,height:28*unit)
                let size = trackLabel.size()
                let scale = min(name.height*0.94/max(1,size.height),name.width/max(1,size.width))
                ctx.saveGState()
                ctx.clip(to:name)
                ctx.translateBy(x:name.minX,y:name.midY-size.height*scale/2)
                ctx.scaleBy(x:scale,y:scale)
                trackLabel.draw(at:.zero)
                ctx.restoreGState()
            }
            ctx.restoreGState()
        }
        let art = stage?.hasArt == true && stage?.picture != nil
        let height = sdvx ? spanY : Double(bounds.height)-24
        let cursor = height * (1 - Double(tuning.lift)/1000)
        let top = height * Double(tuning.top)/1000
        let bottom = cursor - height * Double(tuning.bottom)/1000
        let available = Double(bounds.width)-20
        let laneWidth = SDVXCameraView.widthRatio * (skin?["lane"] == nil ? 544.0/768 : 1)
        let width = sdvx ? stageWidth*laneWidth*view.width :
            min(available,max(180,height*0.78) * (dual ? 2 : 1))
        let center = Double(bounds.midX), left = center-width/2
        let farRatio = sdvx ? view.far : 1
        ctx.saveGState()
        defer {
            ctx.restoreGState()
            if sdvx {
                if effects, let front = stage?.foreground {
                    let w = stageHeight*9/16
                    ctx.saveGState()
                    ctx.clip(to:field)
                    front.draw(in:CGRect(x:field.midX-w/2,y:0,width:w,height:stageHeight),from:.zero,
                               operation:.sourceOver,fraction:1,respectFlipped:true,hints:nil)
                    ctx.restoreGState()
                }
                stage?.hud.draw(ctx,field:field,data:data,time:scenePosition,duration:duration,tuning:tuning,shift:hudShift,combo:true)
            }
            if effects, tuning.noticeMS >= 0, let skin {
                let unit = stageWidth/1080
                for clip in skin.notices where data.laserStarts.indices.contains(clip.side) {
                    let heads = data.laserStarts[clip.side]
                    let i = lowerBound(heads.count) { heads[$0] > position-clip.tail }
                    guard i < heads.count,
                          let key = clip.sprite(remaining:heads[i]-position,leadMS:tuning.noticeMS),
                          let hint = skin.notice(key,side:clip.side,color:tuning.laserColors[clip.side]) else { continue }
                    let x = clip.side == 0 ? field.minX : field.maxX-256*unit
                    let remain = heads[i]-position
                    let lead = tuning.noticeMS == 0 ? clip.lead : Double(tuning.noticeMS)/1000
                    let fade = min(1,max(0,min((lead-remain)/0.105,(remain+clip.tail)/0.100)))
                    let alpha = fade*fade*(3-2*fade)
                    texture(hint,CGRect(x:x,y:stageHeight*(1064.0/1920),width:256*unit,height:320*unit),opacity:alpha)
                }
            }
            if sdvx {
                stage?.hud.draw(ctx,field:field,data:data,time:self.position,duration:duration,tuning:tuning,shift:hudShift,combo:false)
            }
            stage?.hud.readyImage?.draw(in:field,from:.zero,operation:.sourceOver,fraction:1,respectFlipped:true,hints:nil)
        }
        if sdvx {
            ctx.clip(to:field)
            ctx.translateBy(x:0,y:horizon)
        }
        func rotatePlane(_ angle:Double, around axis:Double) {
            guard angle != 0 else { return }
            ctx.translateBy(x:center,y:axis)
            ctx.rotate(by:angle)
            ctx.translateBy(x:-center,y:-axis)
        }
        let cameraPivot = field.midY-horizon
        // The authored spin axis is independent of camera pitch and zoom.
        ctx.saveGState()
        rotatePlane(view.tilt,around:cameraPivot)
        rotatePlane(view.angle-view.tilt,around:stageHeight*SDVXCameraView.pivot-horizon)
        if view.length < 0 {
            ctx.translateBy(x:0,y:2*cursor)
            ctx.scaleBy(x:1,y:-1)
        }
        let unit = stageWidth/1080
        let apron = sdvx ? (deck ? Double(skin?["lane_mask"]?.height ?? 300)*unit :
            max(0,stageHeight-rail)) : 0
        let extensionHeight = min(apron,0.90*height/max(0.001,abs(1-farRatio)))
        let noteBottom = sdvx ? cursor+extensionHeight : bottom
        let beat = data.beat(at:position), span = (sdvx ? SDVXCameraView.visibleBeats*view.travel : 174000.0/36000) / tuning.speed(data)
        // Invert the same projection behind the rail, up to the visible
        // edge of the cabinet. The denominator stays positive past that edge.
        let behind = -extensionHeight*farRatio/(height+(1-farRatio)*extensionHeight)
        let earlier = data.seconds(atBeat:beat+span*behind)
        let start = max(0,min(position-0.065,earlier)), end = data.seconds(atBeat:beat + span)
        func y(_ t: Double) -> Double {
            let z = (data.beat(at:t)-beat)/span
            return cursor - height * (sdvx ? z/(farRatio+(1-farRatio)*min(1,max(behind,z))) : z)
        }
        func laserContact(_ x:Double) -> (x:Double,y:Double) {
            (x,cursor)
        }
        func depth(_ row: Double) -> Double { sdvx ? 1-(1-farRatio)*(cursor-row)/height : 1 }
        // The atlas already contains a taper. Above 90 degrees its wide
        // end moves to the horizon. Mirror the same sample for lane and holds.
        let reversed = farRatio > 1
        let wideDepth = max(farRatio,depth(noteBottom))
        let textureHeight = height*0.99*wideDepth/max(0.0005,abs(1-farRatio))
        func tapered(_ image:CGImage, x:Double, width:Double, alpha:Double) {
            if reversed { ctx.scaleBy(x:1,y:-1) }
            texture(image,CGRect(x:x,y:(reversed ? 0 : noteBottom)-textureHeight,
                                 width:width,height:textureHeight),opacity:alpha)
            if reversed { ctx.scaleBy(x:1,y:-1) }
        }
        func project(_ x: Double, _ y: Double) -> Double {
            sdvx ? center + (x-center)*depth(y) : x
        }
        let separation = fx.split*0.5*(skin?["lane"] == nil ? 768.0/544 : 1)
        func edge(_ i: Int, end: Bool = false) -> Double {
            let right = i > 2 || (i == 2 && !end)
            let position = sdvx && skin?["lane"] != nil ? (112+544*edges[i])/768 : edges[i]
            return left+width*(position+(right ? separation : -separation))
        }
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
        // A turn can add 2.45 half-plates ahead of the 0.1 start plate.
        let markerEnd = sdvx ? data.seconds(atBeat:beat+span*1.25) : end
        let segments = sdvx ? data.lasers.visible(from:start,to:markerEnd) : []
        let outside = segments.contains { $0[3] < 0 || $0[4] < 0 || $0[3] > 1 || $0[4] > 1 }
        let isolate = sdvx && outside && art
        ctx.saveGState()
        let visible = ctx.boundingBoxOfClipPath
        if sdvx {
            ctx.clip(to:CGRect(x:visible.minX,y:0,width:visible.width,height:noteBottom))
            // Add the lasers to the notes, then composite the highway over
            // the stage. Adding directly to a bright scene loses the colour
            // of the part of a wide VOL that travels outside the rails.
            if isolate { ctx.beginTransparencyLayer(auxiliaryInfo:nil) }
        }
        // LaneY withdraws the lane texture, revealing LANECLEARCOL behind
        // the keys. Its motion never changes note positions or the deck.
        let line = sdvx ? Self.lasers[0] : Self.caps[2]
        if fx.clear >> 24 != 0 {
            strip(NSColor(rgb:Int(fx.clear & 0xffffff)),left,left+width,0,cursor,
                  Double(fx.clear>>24)/255*laneAlpha)
        }
        ctx.saveGState()
        if sdvx && fx.lane != 0 {
            let cut = height*fx.laneCut(far:farRatio,travel:view.travel,behind:behind)
            let startY = fx.lane > 0 ? cut : 0, endY = fx.lane > 0 ? noteBottom : cut
            let clip = ctx.boundingBoxOfClipPath
            ctx.clip(to:CGRect(x:clip.minX,y:startY,width:clip.width,height:max(0,endY-startY)))
        }
        if let lane = skin?["lane"] {
            let opacity = Double(fx.tint>>24)/255*laneAlpha
            ctx.saveGState()
            // Let the lane continue behind the knobs. The note clock and the
            // active hit line still stop at the original judgement point.
            let endY = sdvx ? noteBottom : cursor
            let half = width*wideDepth/2
            let extent = half*(1+abs(fx.split))
            ctx.clip(to:CGRect(x:center-extent,y:0,width:extent*2,height:endY))
            func laneHalf(_ direction:Double) {
                ctx.saveGState()
                if direction != 0 {
                    // Translate both halves in lane space. The spacing of
                    // the dividers and keys within a half must stay fixed.
                    let offset = direction*separation*width
                    let shear = offset*(1-farRatio)/height
                    ctx.concatenate(CGAffineTransform(a:1,b:0,c:shear,d:1,tx:offset*depth(0),ty:0))
                    ctx.clip(to:CGRect(x:direction < 0 ? center-half : center,y:0,width:half,height:endY))
                }
                tapered(lane,x:center-half,width:half*2,alpha:opacity)
                if fx.tint & 0xffffff != 0xffffff {
                    strip(NSColor(rgb:Int(fx.tint & 0xffffff)),left,left+width,0,endY,opacity*0.45)
                }
                ctx.restoreGState()
            }
            if fx.split != 0 { laneHalf(-1); laneHalf(1) }
            else { laneHalf(0) }
            ctx.restoreGState()
        } else {
        for i in columns.indices {
            let shade = sdvx && (i == 1 || i == 2) ? 1 : tones[i]
            if fx.tint == 0xffffffff {
                strip(Self.lanes[shade],edge(i),edge(i+1,end:true),0,cursor,laneAlpha*(art ? 0.72 : 1))
            } else {
                let alpha = Double(fx.tint>>24)/255*laneAlpha*(art ? 0.72 : 1)
                strip(Self.lanes[shade],edge(i),edge(i+1,end:true),0,cursor,alpha)
                if fx.tint & 0xffffff != 0xffffff {
                    strip(NSColor(rgb:Int(fx.tint & 0xffffff)),edge(i),edge(i+1,end:true),0,cursor,alpha*0.4)
                }
            }
            if i > 0 { strip(.white,edge(i)-0.4,edge(i)+0.4,0,cursor,0.17*laneAlpha) }
            if i == 2 && fx.split != 0 {
                let mid = edge(i,end:true)
                strip(.white,mid-0.4,mid+0.4,0,cursor,0.17*laneAlpha)
            }
        }
        for side in 0...1 {
            let a = side == 0 ? left-width*separation-4 : left+width*(1+separation)
            strip(.black,a,a+4,0,cursor,laneAlpha)
            strip(sdvx ? Self.lasers[side] : .lightGray,a+0.5,a+3.5,0,cursor,0.82*laneAlpha)
            strip(.white,a+1,a+2,0,cursor,0.7*laneAlpha)
        }
        }
        ctx.restoreGState()
        let deckScale = (stageWidth/1080)*(tuning.deckSize/100)
        let mount = skin?.layout["mount"] ?? [-676,-3,1350,710]
        let authored = stage?.authoredDeck == true
        var active = 0
        ctx.saveGState()
        ctx.clip(to:CGRect(x:sdvx ? visible.minX : 0,y:top,
                           width:sdvx ? visible.width : bounds.width,
                           height:max(0,noteBottom-top)+(!sdvx && tuning.bottom == 0 ? 3 : 0)))
        if laneAlpha < 1 {
            ctx.setAlpha(laneAlpha)
            ctx.beginTransparencyLayer(auxiliaryInfo:nil)
        }
        func drawBars(_ bars:[Double]) {
            var bar = lowerBound(bars.count) { bars[$0] >= position }
            while bar < bars.count, bars[bar] <= end {
                drawLine(y(bars[bar]))
                bar += 1
            }
        }
        func drawLine(_ row:Double) {
            if let line = skin?["line_01_shou"] {
                let w = width*depth(row)*(1+max(0,fx.split)), h = max(1,width*depth(row)*0.021)
                texture(line,CGRect(x:center-w/2,y:row-h/2,width:w,height:h),opacity:0.84)
            } else { strip(.white,left-width*max(0,separation),left+width*(1+max(0,separation)),row,row+1,0.42) }
        }
        if position < 0 { drawBars(data.leadBars) }
        drawBars(effects ? data.effectBars ?? data.bars : data.bars)
        if let next = data.tailBars.first, end >= next { drawBars(data.tailBars) }
        // A whole tapered band is clipped to the visible interval. A single
        // shear maps diagonal lasers to the same perspective as long notes.
        func band(_ image:CGImage,_ u:Double,_ v:Double,_ x0:Double,_ x1:Double,_ half:Double,_ alpha:Double,edge:Int=0) {
            guard v-u > 0.0001 else { return }
            // CG rounds the outside of a fractional clip. Snap both copies
            // of a shared edge to the same scanline before drawing the band.
            var first = u, last = v
            if ctx === laserPlane {
                let scale = abs(ctx.ctm.d)
                first = (u*scale).rounded()/scale
                last = (v*scale).rounded()/scale
            }
            guard last > first else { return }
            ctx.saveGState()
            ctx.setShouldAntialias(false)
            ctx.clip(to:CGRect(x:visible.minX,y:first,width:visible.width,height:last-first))
            ctx.setShouldAntialias(true)
            let slope = (x1-x0)/(v-u)
            ctx.concatenate(CGAffineTransform(a:edge<0 ? -1:1,b:0,c:slope,d:1,tx:x0-slope*u,ty:0))
            let w = half*2*wideDepth
            tapered(image,x:edge==0 ? -w/2:0,width:w,alpha:alpha)
            ctx.restoreGState()
        }
        let notes = data.notes.visible(from:start,to:end)
        let size = min(9,max(3.5,height*0.016))
        // Scan FX intervals once while drawing foreground BT chips. Both
        // sides use the displayed lane, including with a custom BT order.
        var fxIndex = notes.startIndex
        var fxLeft = -1.0, fxRight = -1.0
        func overFX(_ time: Double, _ col: Int) -> Bool {
            while fxIndex < notes.endIndex, notes[fxIndex][0] <= time+0.0005 {
                let other = notes[fxIndex]
                if other[2] == 4 { fxLeft = max(fxLeft,other[1]) }
                if other[2] == 5 { fxRight = max(fxRight,other[1]) }
                fxIndex += 1
            }
            return (col < 2 ? fxLeft : fxRight) >= time-0.0005
        }
        func drawNote(_ event: [Double], fx: Bool) {
            let lane = Int(event[2]), col = fx ? (lane-4)*2 : slots[lane]
            guard col >= 0 else { return }
            let hold = event[1] > event[0]
            let down = event[0] <= position
            let miss = down && missed(lane,min(position,event[1]))
            if down && !miss && event[1] >= position-0.065 { active |= (fx ? 3 : 1) << col }
            let startX = edge(col), endX = edge(col + (fx ? 2 : 1),end:true)
            // 136/272-unit cells. Space the orange bodies by the original
            // two units even at the horizon, independent of the window size.
            let inset = sdvx && skin != nil ? (endX-startX)*(fx ? 1.0/272 : 0.5-(hold ? 0.07 : 0.085)/0.1775) : 0.7
            let a = startX+inset, b = endX-inset
            let color = Self.caps[fx ? 3 : tones[col]]
            if effects && down && !miss && skin?["hold_0"] == nil {
                let heat = max(0,1-max(0,position-event[1])/0.065)
                for k in 0..<6 {
                    let row = cursor-height*0.026*Double(k)
                    strip(color,a,b,row-height*0.026,row,heat*Double(6-k)*0.048)
                }
            }
            let head = sdvx ? y(event[0]) : min(cursor,y(event[0])), tail = y(event[1])
            if head < top-size || tail > noteBottom+size { return }
            func cap(_ row: Double, tailCap: Bool = false) {
                let h = max(2,(fx ? size*1.3 : size) * depth(row))
                let chip = fx ? "notes_FX_chip" : "notes_BT_chip"
                let key: String
                if tailCap { key = "notes_FX_long_end" }
                else if hold { key = fx ? "notes_FX_long_st" : "notes_BT_long_st" }
                else if fx {
                    let sampled = data.fxSounds.indices.contains(lane-4) && data.fxSounds[lane-4].contains(event[0])
                    key = sampled ? "notes_FX_sound" : chip
                } else { key = sdvx && overFX(event[0],col) ? "notes_BT_onFX" : chip }
                if tailCap && skin != nil && (!fx || skin?[key] == nil) { return }
                if let sprite = skin?[key] ?? skin?[chip] {
                    let w = project(b,row)-project(a,row)
                    // The shorter end texture closes the long note at its own
                    // height instead of looking like a separate chip.
                    let face = (endX-startX)*depth(row)
                    let capHeight = max(1,face*Double(sprite.height)/(fx ? 272 : 136))
                    let top = tailCap ? row-capHeight : hold ? row : row-capHeight/2
                    texture(sprite,CGRect(x:project(a,row),y:top,width:w,height:capHeight))
                    return
                }
                let u = row-h/2
                strip(.black,a,b,u-0.5,u+h+0.8)
                strip(color,a,b,u,u+h)
                strip(.white,a,b,u,u+1,0.92)
                strip(.white,a+1,b-1,u+1,u+h*0.48,0.3)
                strip(.black,a,b,u+h*0.74,u+h,0.26)
            }
            if hold {
                let u = max(-size,tail), v = min(head,noteBottom)
                let prefix = fx ? "band_notes_FX_long_" : "band_notes_BT_long_"
                let state = !down ? "lp" : miss ? "offlp" : "onlp"
                if fx, let sprite = skin?["edge_notes_FX_long_"+state] ?? skin?["edge_notes_FX_long_lp"] {
                    let seam = col==0 ? endX : startX
                    band(sprite,u,v,project(seam,u),project(seam,v),(endX-startX)/2,1,edge:col==0 ? -1:1)
                } else if let sprite = skin?[prefix+state] ?? skin?[prefix+"lp"] {
                    let middle = (a+b)/2
                    band(sprite,u,v,project(middle,u),project(middle,v),(b-a)/2,1)
                } else {
                    strip(color,a,b,u,v,down && !miss ? 0.78 : 0.47)
                    strip(color,a,a+1.5,u,v); strip(color,b-1.5,b,u,v)
                }
                if tail > -size { cap(tail,tailCap:true) }
            }
            if !sdvx || !down || (hold && head <= noteBottom) { cap(head) }
        }
        if sdvx {
            // A chip crosses the full width of a held lane. Keep BT chips
            // above their FX backing plate even at a hold's first/last tick.
            for hold in [true,false] {
                for note in notes where note[1] >= start && note[2] >= 4 && (note[1] > note[0]) == hold { drawNote(note,fx:true) }
                for note in notes where note[1] >= start && note[2] < 4 && (note[1] > note[0]) == hold { drawNote(note,fx:false) }
            }
        } else {
            for note in notes where note[1] >= start { drawNote(note,fx:false) }
        }
        if sdvx && !segments.isEmpty {
            // Rasterize both lasers on one pixel grid. ScaX can exceed 2:
            // size the off-lane surface to the visible portrait after rotation.
            let radius = width * (skin?["notes_AD_00_h_lp"] == nil ? 0.0625 : Self.laserHalfWidth)
            let extent = 2*max(center-visible.minX,visible.maxX-center)
            let plane = beginLasers(in:ctx,center:center,width:outside ? extent : min(extent,width*wideDepth),height:noteBottom)
            if let plane { ctx = plane.context }
            ctx.saveGState()
            ctx.setBlendMode(.plusLighter)
            for side in 0...1 {
                let choice = tuning.laserColors[side]
                let color = choice.tint.cgColor
                let prefix = "notes_AD_0\(choice.rawValue)"
                let ribbonImage = skin?["band_"+prefix+"_h_lp"]
                let state = ChartTimeline.heldLaser(at:position,missed:missed(side+6,position))
                let activeImage = skin?["band_"+prefix+"_h_"+state]
                let heads = data.laserStarts.indices.contains(side) ? data.laserStarts[side] : []
                let next = lowerBound(heads.count) { heads[$0] > position }
                let nextStart = next < heads.count ? heads[next] : Double.infinity
                var lastMarker = -1.0
                let body = CGMutablePath(), borders = CGMutablePath(), sheen = CGMutablePath()
                let slams = CGMutablePath()
                func flush() {
                    func fill(_ path: CGPath, _ tint: CGColor, _ alpha: CGFloat) {
                        if path.isEmpty { return }
                        ctx.setFillColor(tint); ctx.setAlpha(alpha); ctx.addPath(path); ctx.fillPath()
                    }
                    fill(body,color,0.75)
                    fill(sheen,CGColor.white,0.22)
                    fill(slams,color,0.84)
                    fill(borders,CGColor.white,0.84)
                }
                let ends = data.laserEnds.indices.contains(side) ? data.laserEnds[side] : []
                let chainStart = next > 0 ? heads[next-1] : -Double.infinity
                let endIndex = lowerBound(ends.count) { ends[$0][0] >= chainStart }
                let chainEnd = endIndex < ends.count ? ends[endIndex][0] : nextStart
                func chain(_ time:Double) -> Int {
                    lowerBound(heads.count) { heads[$0] > time }
                }
                func laserRow(_ t:Double) -> Double {
                    if t <= end { return y(t) }
                    return ChartTimeline.approachRow(1-(data.beat(at:t)-beat)/span,height:height,far:farRatio)
                }
                func footprint(_ row: Double) -> (length: Double, half: Double) {
                    ChartTimeline.laserTip(row:row,height:height,far:farRatio,radius:radius)
                }
                // The plate precedes the authored head by 0.1 in lane space.
                // Let its near end cross the horizon before the ribbon arrives.
                func drawMarker(_ image:CGImage, _ x0:Double, _ row:Double) {
                    let plate = footprint(row), bottom = row+plate.length
                    guard bottom > 0, plate.length > 0 else { return }
                    let half = radius*depth((row+bottom)/2)
                    let slope = (x0-center)*(1-farRatio)/height
                    ctx.saveGState()
                    ctx.concatenate(CGAffineTransform(a:1,b:0,c:slope,d:1,tx:project(x0,0),ty:0))
                    texture(image,CGRect(x:-half,y:row-plate.length*0.04,width:2*half,height:plate.length))
                    ctx.restoreGState()
                }
                var joints = [Double:(y:Double,h:Double,chain:Int)]()
                for s in segments where Int(s[2]) == side && s[0] == s[1] {
                    let row = laserRow(s[0])
                    guard row <= noteBottom+radius*3 else { continue }
                    joints[s[0]] = (row,footprint(row).half,chain(s[0]))
                }
                // Ease the entire approach into the turn. Moving only the
                // last subdivision can invert a short segment on tight curves.
                func trimmed(_ row:Double, _ time:Double, _ end:Bool, _ chain:Int) -> Double {
                    guard !joints.isEmpty else { return row }
                    var lead = 0.0, trail = 0.0
                    for (t,joint) in joints where joint.chain == chain {
                        let h = max(0,joint.h-abs(row-joint.y)/3)
                        if t > time || t == time && end { lead = max(lead,h) }
                        else { trail = max(trail,h) }
                    }
                    return row+lead-trail
                }
                func ribbon(_ path: CGMutablePath, _ x0: Double, _ x1: Double, _ u: Double, _ v: Double, _ l: Double, _ r: Double) {
                    guard v > u else { return }
                    let (l,r) = (min(l,r),max(l,r))
                    path.move(to:CGPoint(x:project(x0+l,u),y:u))
                    path.addLine(to:CGPoint(x:project(x0+r,u),y:u))
                    path.addLine(to:CGPoint(x:project(x1+r,v),y:v))
                    path.addLine(to:CGPoint(x:project(x1+l,v),y:v))
                    path.closeSubpath()
                }
                func x(_ value: Double) -> Double { left + radius + (width-2*radius) * value }
                for segment in segments where Int(segment[2]) == side && segment[1] >= start {
                    let id = chain(segment[0])
                    let head = id > 0 && heads[id-1] == segment[0]
                    if segment[0] > end && segment[0] != segment[1] {
                        if head, segment[0] != lastMarker, let marker = skin?[prefix + (side == 0 ? "_stL" : "_stR")] {
                            drawMarker(marker,x(segment[3]),laserRow(segment[0]))
                            lastMarker = segment[0]
                        }
                        continue
                    }
                    let current = effects && position <= chainEnd && segment[0] >= chainStart &&
                        segment[0] < nextStart && (next > 0 || segment[0] <= position)
                    let line = ChartTimeline.visibleLaser(segment,from:min(earlier,position),to:markerEnd)
                    let instant = segment[0] == segment[1]
                    let turn = instant ? joints[segment[0]] : nil
                    let a = turn?.y ?? y(line.start), b = laserRow(min(markerEnd,line.end))
                    if (!instant && a < top-radius) || b > noteBottom+radius { continue }
                    let x0 = x(line.x0), x1 = x(line.x1)
                    let h = turn?.h ?? 0, tip = h*2.45
                    if head, segment[0] > position, segment[0] != lastMarker,
                       let marker = skin?[prefix + (side == 0 ? "_stL" : "_stR")] {
                        lastMarker = segment[0]
                        drawMarker(marker,x0,a+tip)
                    }
                    if instant {
                        guard h > 0, a+tip > 0 else { continue }
                        let last = lowerBound(ends.count) { ends[$0][0] >= segment[0] }
                        let tail = last < ends.count && ends[last][0] == segment[0]
                        if let image = (current ? activeImage : nil) ?? ribbonImage {
                            if head {
                                band(image,a+h,a+tip,project(x0,a+h),project(x0,a+tip),radius,1)
                            }
                            if tail {
                                band(image,a-tip,a-h,project(x1,a-tip),project(x1,a-h),radius,1)
                            }
                        }
                        let lo = min(x0,x1)-radius, hi = max(x0,x1)+radius
                        let n = Int((abs(x1-x0)*2/radius).rounded())
                        let joint = prefix+"_join_"+(current ? state : "lp")+"_R_"+String(n)
                        if n <= 35, let corner = skin?[joint] {
                            // The atlas quantizes turn length; fit both openings
                            // to the real endpoints, not to the quantized width.
                            let ratio = Double(n)/4, w = 2*radius*depth(a)
                            let u = a-h, v = a+h
                            let xAtU = project(x1,u)-w*(0.5+(x1>x0 ? ratio : 0))
                            let xAtV = project(x0,v)-w*(0.5+(x1<x0 ? ratio : 0))
                            let shear = (xAtV-xAtU)/(v-u)
                            ctx.saveGState()
                            ctx.concatenate(CGAffineTransform(a:1,b:0,c:shear,d:1,tx:xAtU-u*shear,ty:0))
                            if x1 < x0 {
                                ctx.translateBy(x:w*(1+ratio),y:0)
                                ctx.scaleBy(x:-1,y:1)
                            }
                            texture(corner,CGRect(x:0,y:u,width:w*(1+ratio),height:v-u))
                            ctx.restoreGState()
                            continue
                        }
                        if let sprite = skin?[prefix + (current ? "_w_"+state : "_w_lp")] ?? skin?[prefix+"_w_lp"] {
                            texture(sprite,CGRect(x:project(lo,a),y:a-h,width:(hi-lo)*depth(a),height:2*h))
                        } else { ribbon(slams,lo,lo,a-h,a+h,0,hi-lo) }
                        let run = abs(x1-x0)
                        let upperX = x1 > x0 ? lo : lo+2*radius
                        let lowerX = x1 > x0 ? lo+2*radius : lo
                        ribbon(borders,upperX,upperX,a-h,a-h+1,0,run)
                        ribbon(borders,lowerX,lowerX,a+h-1,a+h,0,run)
                        ribbon(borders,lo,lo,a-h,a+h,0,1)
                        ribbon(borders,hi,hi,a-h,a+h,-1,0)
                    } else {
                        let upper = trimmed(b,segment[1],true,id), lower = trimmed(a,segment[0],false,id)
                        func runBand(_ topRow:Double,_ bottomRow:Double,_ farX:Double,_ nearX:Double) {
                            let u = max(topRow,top-1), v = min(bottomRow,noteBottom)
                            guard v > u else { return }
                            func at(_ row:Double) -> Double {
                                let p = (row-topRow)/(bottomRow-topRow)
                                return center + ((farX-center)*depth(topRow)*(1-p)
                                    + (nearX-center)*depth(bottomRow)*p)/depth(row)
                            }
                            let near = at(v), far = at(u)
                            if let image = (current ? activeImage : nil) ?? ribbonImage {
                                band(image,u,v,project(far,u),project(near,v),radius,1)
                                return
                            }
                            ribbon(body,far,near,u,v,-radius,radius)
                            for dir in [-1.0,1.0] {
                                let edge = radius * dir
                                ribbon(sheen,far,near,u,v,edge*0.68,edge)
                                ribbon(borders,far,near,u,v,edge*0.93,edge)
                            }
                        }
                        if line.start < position, position < line.end, upper < cursor, cursor < lower {
                            let p = (position-line.start)/(line.end-line.start)
                            let contact = x0+(x1-x0)*p
                            runBand(upper,cursor,x1,contact)
                            runBand(cursor,lower,contact,x0)
                        } else {
                            runBand(upper,lower,x1,x0)
                        }
                    }
                }
                flush()
            }
            ctx.restoreGState()
            if let plane {
                ctx = destination
                plane.context.restoreGState()
                if let image = plane.context.makeImage() {
                    ctx.saveGState()
                    ctx.setBlendMode(.plusLighter)
                    ctx.interpolationQuality = .low
                    texture(image,plane.rect)
                    ctx.restoreGState()
                }
            }
        }
        if laneAlpha < 1 { ctx.endTransparencyLayer() }
        ctx.restoreGState()
        if isolate { ctx.endTransparencyLayer() }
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
        ctx.restoreGState()
        ctx.saveGState()
        rotatePlane(view.deck,around:cameraPivot)
        if deck, let mask = skin?["lane_mask"] {
            let unit = stageWidth/1080
            let w = Double(mask.width)*unit
            ctx.saveGState()
            ctx.setBlendMode(.multiply)
            texture(mask,CGRect(x:center-w/2,y:cursor,width:w,height:Double(mask.height)*unit),
                    opacity:laneAlpha*(1-min(1,abs(fx.lane)))*max(0,cos(view.angle-view.deck)))
            ctx.restoreGState()
        }
        if let image = stage?.deck {
            let frame = authored ? [-900.0,-19,1800,648] : mount
            texture(image,CGRect(x:center+frame[0]*deckScale,y:cursor+frame[1]*deckScale,
                                 width:frame[2]*deckScale,height:frame[3]*deckScale))
        }
        ctx.restoreGState()
        var cursorPositions: [Double?] = [nil,nil]
        let vivid = stage?.displayedVersion == 5
        let slamTime = vivid ? 0.25 : 1.0/6
        if effects, tuning.display.showJudgement, let skin {
            let unit = stageWidth/1080
            ctx.saveGState()
            defer { ctx.restoreGState() }
            rotatePlane(view.deck,around:cameraPivot)
            let mode = tuning.display.judgement
            let wordY = Double(3-tuning.display.judgementPosition)*32
            var drawn = 0
            for note in data.notes.visible(from:position-56.0/120,to:position).reversed() {
                let lane = Int(note[2]), isFX = lane >= 4
                let column = isFX ? (lane-4)*2 : slots[lane]
                let elapsed = position-note[0]
                guard column >= 0, elapsed >= 0, drawn & (1<<lane) == 0 else { continue }
                drawn |= 1<<lane
                let x = (edge(column)+edge(column+(isFX ? 2 : 1),end:true))/2
                let tick = Int(elapsed*120)
                let holding = note[1] > note[0] && note[1] >= position
                let fail = holding && missed(lane,position)
                // Keep the burst on the judgment line; only move the text.
                func effect(_ key:String, shift:Double = 0) {
                    guard let image = skin[key] else { return }
                    if let box = skin.layout[key], box.count == 5 {
                        texture(image,CGRect(x:x+box[0]*unit,y:cursor+(box[1]+shift)*unit,
                               width:box[2]*unit,height:box[3]*unit),opacity:box[4])
                    } else if vivid {
                        texture(image,CGRect(x:x-212*unit,y:cursor+(-212+wordY)*unit,width:424*unit,height:424*unit))
                    }
                }
                if holding && !fail && tick >= 32 { effect("hold_\(tick%30)") }
                if tick >= 56 { continue }
                let outcome = run?.outcome(note[0],lane:lane,fallback:mode) ?? mode
                let hitMode = fail ? "error" : outcome
                let key = "hit_\(hitMode)_\(tick)"
                if (!fail || vivid) && (!vivid || tuning.display.judgementPosition > 1) { effect(key) }
                if tuning.display.judgementPosition > 1 { effect("word_"+key,shift:wordY) }
            }
        }
        rotatePlane(view.deck,around:cameraPivot)
        if effects {
            let unit = stageWidth/1080
            let radius = width * (skin?["notes_AD_00_h_lp"] == nil ? 0.0625 : Self.laserHalfWidth)
            if let skin, !vivid {
                for (side,ends) in data.laserEnds.prefix(2).enumerated() {
                    let i = lowerBound(ends.count) { ends[$0][0] > position }
                    guard i > 0 else { continue }
                    let end = ends[i-1], tick = Int((position-end[0])*120)
                    guard tick >= 0, tick < 50, !missed(side+6,end[0]) else { continue }
                    let key = "release_\(side)_\(tick)"
                    if let image = skin.notice(key,side:side,color:tuning.laserColors[side]),
                       let b = skin.layout[key], b.count == 5 {
                        let contact = laserContact(left+radius+(width-2*radius)*end[1])
                        texture(image,CGRect(x:contact.x+b[0]*unit,y:contact.y+b[1]*unit,
                                width:b[2]*unit,height:b[3]*unit),opacity:b[4])
                    }
                }
            }
            for laser in data.lasers.visible(from:position-slamTime,to:position) {
                let side = Int(laser[2]), elapsed = position-laser[0]
                guard elapsed >= 0, !missed(side+6,min(position,laser[1])) else { continue }
                if laser[0] < laser[1] {
                    guard position <= laser[1] else { continue }
                    let progress = elapsed/(laser[1]-laser[0])
                    cursorPositions[side] = left+radius+(width-2*radius)*(laser[3]+(laser[4]-laser[3])*progress)
                } else if elapsed < slamTime {
                    let x = left+radius+(width-2*radius)*laser[4]
                    if elapsed < 0.056 { cursorPositions[side] = x }
                    let contact = laserContact(x)
                    let key = "slam_\(side)_\(Int(elapsed*120))"
                    if let hit = skin?.notice(key,side:side,color:tuning.laserColors[side]) {
                        let box = skin?.layout[key] ?? [-275,-200,550,400,1]
                        ctx.saveGState(); ctx.setBlendMode(.screen)
                        if !vivid && laser[4] < laser[3] {
                            ctx.translateBy(x:2*contact.x,y:0); ctx.scaleBy(x:-1,y:1)
                        }
                        texture(hit,CGRect(x:contact.x+box[0]*unit,y:contact.y+box[1]*unit,
                                width:box[2]*unit,height:box[3]*unit),opacity:box[4])
                        ctx.restoreGState()
                    } else {
                        rect(tuning.laserColors[side].tint,contact.x-radius,contact.y-6,radius*2,9,max(0,1-elapsed*6))
                    }
                }
            }
        }
        if !deck {
        ctx.saveGState()
        ctx.translateBy(x:0,y:-hudShift*28)
        for i in columns.indices {
            let down = (active & (1 << i)) != 0
            let a = edge(i)+0.6, w = edge(i+1,end:true)-a-0.6
            let color = Self.caps[tones[i]]
            rect(color,a,cursor+3,w,19,down ? 0.81 : 0.18)
            rect(color,a,cursor+3,w,2,down ? 1 : 0.42)
            if down { rect(color,a,cursor-12,w,12,0.33) }
            let text = labels[i], size = text.size()
            ctx.setAlpha(1)
            if size.width <= w { text.draw(at:NSPoint(x:a+(w-Double(size.width))/2,y:cursor+6)) }
        }
        ctx.restoreGState()
        }
        if !sdvx || tuning.display.showRail {
            if deck, let line = skin?["judgement"] {
                let scale = stageWidth/1080
                let w = Double(line.width)*scale, h = Double(line.height)*scale
                texture(line,CGRect(x:center-w/2,y:cursor-h/2,width:w,height:h))
            } else if let judgement = skin?["hantei_line01"] {
                let w = min(stageWidth*1.16,width*2.20), h = max(2,w*Double(judgement.height)/Double(judgement.width))
                texture(judgement,CGRect(x:center-w/2,y:cursor-h/2,width:w,height:h))
            } else {
                rect(line,left-4,cursor-4,width+8,8,0.23)
                rect(line,left-4,cursor-1.5,width+8,3)
                rect(.white,left-4,cursor-0.5,width+8,1,0.86)
            }
        }
        if effects, let skin {
            let scale = stageWidth/1080
            // A short slam crosses the entire rail too. Keep earlier trails
            // visible when several slams arrive in quick succession.
            let turns = stage?.turnEffects
            let frame = (turns?.layout["turn"]).flatMap { $0.count == 5 && $0[3] > 0 ? $0 : nil } ?? [0,0,0,120,0]
            let lifetime = max(slamTime,frame[4]/frame[3])
            for laser in data.lasers.visible(from:position-lifetime,to:position) {
                let side = Int(laser[2]), elapsed = position-laser[0]
                guard laser[0] == laser[1], laser[3] != laser[4], elapsed >= 0,
                      !missed(side+6,laser[0]) else { continue }
                let right = laser[4] > laser[3], tone = tuning.laserColors[side].rawValue
                ctx.saveGState()
                ctx.setBlendMode(.plusLighter)
                if let light = turns?["turn_\(tone)_\(Int(elapsed*frame[3]))"] {
                    ctx.translateBy(x:center,y:cursor)
                    if right { ctx.scaleBy(x:-1,y:1) }
                    texture(light,CGRect(x:-(frame[0]/2)*scale,y:-frame[2]*scale,
                                         width:frame[0]*scale,height:frame[1]*scale))
                } else if elapsed < slamTime, let stops = skin.layout["contacts"], stops.count == 2,
                          let sweep = skin[right ? "sweep_right" : "sweep_left"] {
                    let leftEnd = center+stops[0]*scale, rightEnd = center+stops[1]*scale
                    ctx.clip(to:CGRect(x:leftEnd-16*scale,y:cursor-65*scale,
                                       width:rightEnd-leftEnd+32*scale,height:130*scale))
                    let t = elapsed/slamTime, step = min(1,t/0.78)
                    let x = leftEnd+(rightEnd-leftEnd)*(right ? step : 1-step)
                    texture(sweep,CGRect(x:x-(right ? 270 : 50)*scale,y:cursor-50*scale,
                                         width:320*scale,height:100*scale),opacity:min(1,(1-t)/0.22))
                }
                ctx.restoreGState()
            }
            for side in 0...1 {
                guard let x = cursorPositions[side] else { continue }
                let contact = laserContact(x)
                ctx.saveGState()
                ctx.translateBy(x:contact.x-x,y:contact.y-cursor)
                let tone = tuning.laserColors[side].rawValue
                let heads = data.laserStarts.indices.contains(side) ? data.laserStarts[side] : []
                let count = lowerBound(heads.count) { heads[$0] > position }
                let tick = max(0, Int((position-(count > 0 ? heads[count-1] : 0))*120))
                ctx.saveGState()
                // Both rays are children of the travelling pointer. The
                // console's physical knob lights have their own anchors.
                if let glow = skin[["ef_cursor_sb","ef_cursor_sr","ef_cursor_sg","ef_cursor_sy"][tone]],
                   let rays = skin.layout["rays_\(tick%120)"], rays.count == 8 {
                    for i in [0,4] {
                        let w = rays[i+1]*scale
                        texture(glow,CGRect(x:x-w/2,y:cursor+rays[i]*scale,width:w,height:rays[i+2]*scale),
                                opacity:rays[i+3])
                    }
                }
                if vivid, let loop = skin.layout["spin_\(side)"], loop.count == 5, loop[4] >= 1 {
                    let index = Int(Double(tick)*loop[3]/120)%Int(loop[4])
                    if let spin = skin.notice("spin_\(side)_\(index)",side:side,color:tuning.laserColors[side]) {
                        texture(spin,CGRect(x:x-(loop[0]/2)*scale,y:cursor-loop[2]*scale,
                                            width:loop[0]*scale,height:loop[1]*scale))
                    }
                } else if let spin = skin["spin_\(tone)_\(tick%30)"] {
                    texture(spin,CGRect(x:x-70*scale,y:cursor-58.8*scale,width:140*scale,height:126*scale))
                }
                ctx.restoreGState()
                if let pointer = vivid ? skin.notice("cursor_\(side)",side:side,color:tuning.laserColors[side]) :
                    (skin["cursor_\(tone)"] ?? skin["cursor_\(side)"]) {
                    texture(pointer,CGRect(x:x-60*scale,y:cursor-65*scale,width:120*scale,height:130*scale))
                }
                ctx.restoreGState()
                if deck, skin.deckBoxes.isEmpty, let ring = skin[side == 0 ? "io_eff_wa_l_10" : "io_eff_wa_R_10"] {
                    let s = scale*tuning.deckSize/100
                    let knob = center+(side == 0 ? -420 : 420)*s
                    ctx.saveGState(); ctx.setBlendMode(.plusLighter)
                    texture(ring,CGRect(x:knob-176*s,y:cursor-72*s,width:352*s,height:302*s))
                    ctx.restoreGState()
                }
            }
        }
        if deck, effects, let skin, !skin.deckBoxes.isEmpty, let stage, stage.deck != nil {
            let adjust = skin.deckBoxes[stage.deckName ?? ""]
            let factor = adjust?.first ?? 1
            let sx = authored ? deckScale : deckScale*(mount[2]/1350)*factor
            let sy = authored ? deckScale : deckScale*(mount[3]/710)*factor
            let x0 = authored ? center-600*sx : center+(mount[0]+mount[2]/2)*deckScale-599*sx
            let y0 = authored ? cursor-121*sy : cursor+(mount[1]+(adjust?[1] ?? 0)*mount[3]/710)*deckScale-118*sy
            let style = skin.deckStyles[stage.deckName ?? ""] ?? "v"
            func light(_ slot:Int,_ frame:Int) {
                let name = "deck_\(style)_\(slot)"
                guard let rect = skin.deckBoxes[name], rect.count == 4, let lamp = skin[name+"_\(frame)"], lamp.width > 1 else { return }
                texture(lamp,CGRect(x:x0+rect[0]*sx,y:y0+rect[1]*sy,width:rect[2]*sx,height:rect[3]*sy))
            }
            ctx.saveGState()
            ctx.setBlendMode(.plusLighter)
            for note in data.notes.visible(from:position-0.067,to:position) {
                let lane = Int(note[2])
                let elapsed = position-note[0]
                let index = Int(elapsed*120)
                if index >= 8 && note[1] < position || missed(lane,min(position,note[1])) { continue }
                let slot = lane < 4 ? slots[lane] : lane
                if slot >= 0 { light(slot,index < 8 ? index : 8+Int((elapsed-8.0/120)*30)%5) }
            }
            for side in 0...1 where data.laserStarts.indices.contains(side) {
                let heads = data.laserStarts[side]
                let index = lowerBound(heads.count) { heads[$0] > position }
                if cursorPositions[side] != nil && index > 0 {
                    let f = max(0,Int((position-heads[index-1])*30))
                    light(6+side,f<8 ? f : 8+(f-8)%6)
                } else if index < heads.count && tuning.noticeMS >= 0 {
                    let lead = tuning.noticeMS > 0 ? Double(tuning.noticeMS)/1000 : (skin.notices.first(where:{ $0.side == side })?.lead ?? 7.0/6)
                    let age = position+lead-heads[index]
                    if age >= 0 { light(6+side,14+Int(age*30)%9) }
                }
            }
            ctx.restoreGState()
        }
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
    private(set) var worker: Backend?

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
            ChartPreview(player:session.player,timeline:session.timeline,error:session.error,
                         movieSource:session.ready ? .bms(session,path) : nil)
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

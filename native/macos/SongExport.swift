import AppKit
import AVKit
import SwiftUI

struct SongBank: Decodable, Identifiable { let id: String; let name: String }
struct SongChart: Decodable, Identifiable { let id: Int; let name: String; let bank: String? }
struct SongInfo: Decodable {
    let banks: [SongBank]
    let bank: String
    let charts: [SongChart]
    let needs_chart: Bool
    let sdvx: Bool?
    let default_chart: Int?
}

struct SongStudioHost<Content: View>: View {
    @StateObject private var studio: SongStudio
    private let content: (SongStudio) -> Content

    init(model: ViewerModel, @ViewBuilder content: @escaping (SongStudio) -> Content) {
        _studio = StateObject(wrappedValue: SongStudio(model:model))
        self.content = content
    }

    var body: some View { content(studio) }
}

struct SongExportView: View {
    @ObservedObject private var appLanguage = AppLanguage.shared
    @ObservedObject private var model: ViewerModel
    @ObservedObject private var studio: SongStudio
    private let previewOnly: Bool
    init(studio: SongStudio, previewOnly: Bool = false) {
        self.previewOnly = previewOnly
        self.model = studio.model
        self.studio = studio
    }
    @ViewBuilder private var content: some View {
        if previewOnly, studio.showChart, let chart = studio.chartData {
            if chart.sdvx {
                SDVXWorkspace(studio:studio,data:chart).id(ObjectIdentifier(chart))
            } else {
                ChartHighway(player:studio.player,data:chart,preferences:studio.chartPreferences,
                             movieSource:.song(studio),picture:studio.showsVisuals ? studio.previewImage : nil)
                    .id(ObjectIdentifier(chart))
            }
        } else {
            regularContent
        }
    }
    private var regularContent: some View {
        VStack(alignment:.leading,spacing:12) {
            if !previewOnly { HStack {
                Text(tr("音频/视频导出")).font(.title2.bold()).lineLimit(1)
                Spacer()
                if !studio.originalAudio {
                    Picker(tr("内容"),selection:$studio.videoMode) { Text(tr("音频")).tag(false); Text(tr("视频")).tag(true) }
                        .pickerStyle(.segmented).labelsHidden().frame(width:180).disabled(studio.busy)
                }
            } }
            if previewOnly {
                VStack(spacing:0) {
                    if studio.showsVisuals || studio.showChart {
                        HStack(spacing:8) {
                            if studio.showsVisuals { SongPicture(image:studio.previewImage) }
                            if studio.showChart {
                                ChartPreview(player:studio.player,timeline:nil,error:studio.chartError)
                            }
                        }
                    }
                    NativeMediaPlayer(player:studio.player)
                        .frame(minHeight:studio.showsVisuals || studio.showChart ? 48 : 160,
                               maxHeight:studio.showsVisuals || studio.showChart ? 48 : .infinity)
                }.layoutPriority(1)
            }
            ScrollView {
                VStack(alignment:.leading,spacing:12) {
                    if previewOnly {
                        SongPreviewControls(studio:studio,model:model)
                    } else {
                        exportControls
                    }
                }
            }.frame(height:previewOnly ? (studio.isSDVX ? (studio.showChart ? 32 : 62) : studio.layerStates.isEmpty ? 120 : 175) : nil)
                .frame(maxHeight:previewOnly ? nil : studio.videoMode ? 330 : 130).disabled(studio.busy)
            Text(tr(studio.status)).font(.caption).lineLimit(2).textSelection(.enabled)
            HStack {
                if studio.busy { ProgressView().controlSize(.small) }
                if previewOnly {
                    Button(tr("播放")) { studio.preview() }.disabled(studio.busy || !studio.canPreview)
                    Button(tr("暂停")) { studio.player.pause() }
                    AudioRatePicker(player:studio.player)
                }
                Spacer()
                if studio.busy { Button(tr("取消处理"),action:studio.cancel) }
                else if !previewOnly {
                    Button(tr("关闭")) { model.showSongExport = false }.keyboardShortcut(.cancelAction)
                    if studio.videoMode && !studio.originalAudio {
                        Button(tr("导出 GIF…")) { studio.export(video:true,gif:true) }.disabled(!studio.canPreview).help(tr("GIF：50 FPS，无音频"))
                    }
                    Button(tr(studio.originalAudio ? "导出原格式…" : studio.videoMode ? "导出 MP4…" : "导出 WAV…")) { studio.export(video:studio.videoMode) }.disabled(!studio.canPreview)
                }
            }
        }.padding(previewOnly ? 14 : 22).frame(width:previewOnly ? nil : 720)
    }
    var body: some View {
        content.interactiveDismissDisabled(studio.busy)
            .task { if previewOnly { model.mediaControls.use(studio) }; studio.load(preview:previewOnly) }
            .task(id:studio.audioSelection) { if previewOnly { await studio.refreshPreviewAudio() } }
            .task(id:studio.chartSelection) { if previewOnly { await studio.refreshChart() } }
            .task(id:studio.visualSelection) { if previewOnly { await studio.refreshVisuals() } }
            .onDisappear { studio.cancel(); if previewOnly { model.mediaControls.use(nil) } }
            .onChange(of:studio.originalAudio) { studio.changeAudioSource() }
            .onChange(of:studio.bank) { if !previewOnly && !studio.busy { studio.refresh() } }
            .onChange(of:studio.chart) { if !studio.busy { studio.chartChanged() } }
            .onChange(of:studio.songPath) { if !studio.busy { studio.songChanged() } }
            .onChange(of:studio.videoMode) { if !previewOnly { studio.prepareLayer() } }
            .onReceive(NotificationCenter.default.publisher(for:.AVPlayerItemTimeJumped)) { event in
                if previewOnly, let item = event.object as? AVPlayerItem, item === studio.player.currentItem {
                    studio.drawVisualFrame(seek:true)
                }
            }
            .onReceive(NotificationCenter.default.publisher(for:.AVPlayerItemDidPlayToEndTime)) { event in
                guard previewOnly, model.loop, !(studio.showChart && studio.chartData?.sdvx == true),
                      let item = event.object as? AVPlayerItem, item === studio.player.currentItem else { return }
                studio.player.seek(to:.zero); studio.player.play()
            }
    }
    @ViewBuilder private var exportControls: some View {
        if studio.originalAsset != nil && model.canExportSong {
            Picker(tr("来源"),selection:$studio.originalAudio) { Text(tr("完整乐曲")).tag(false); Text(tr("原音轨")).tag(true) }.pickerStyle(.segmented)
        }
        if studio.originalAudio {
            Text(studio.originalAsset?.name ?? "").lineLimit(1)
            Text(tr("原格式：\(URL(fileURLWithPath:studio.originalName).pathExtension.uppercased())")).font(.caption).foregroundStyle(.secondary)
        } else {
            HStack {
                if !studio.songs.isEmpty {
                    Picker(tr("对应乐曲"),selection:$studio.songPath) { ForEach(studio.songs) { Text($0.name).tag($0.path) } }
                }
                Spacer(); Button(tr("选择乐曲…"),action:studio.chooseSong)
            }
            if let info = studio.info {
                HStack {
                    Picker(tr("音频包"),selection:$studio.bank) { ForEach(info.banks) { Text($0.name).tag($0.id) } }
                    Picker(tr("谱面"),selection:$studio.chart) { ForEach(info.charts) { Text(tr($0.name)).tag($0.id) } }
                    Button(tr("选择谱面…")) { studio.choose("chart") }
                    if studio.isSDVX { Toggle(tr("谱面音效"),isOn:$studio.sdvxEffects) }
                }
                if info.needs_chart { Text(tr("需要配套 .1 谱面")).font(.caption).foregroundStyle(.secondary) }
            }
            if studio.videoMode { videoSettings }
        }
    }
    private var videoSettings: some View {
        VStack(alignment:.leading,spacing:12) {
            HStack {
                Toggle(tr("BGA"),isOn:$studio.useBGA).frame(width:70,alignment:.leading)
                TextField(tr("选择或输入 BGA 路径"),text:Binding(get:{ studio.bgaPath },set:{ studio.bgaPath = $0; studio.useBGA = !$0.isEmpty }))
                    .textFieldStyle(.roundedBorder).onSubmit { studio.setVisualPath("bga",studio.bgaPath) }
                Button(tr("选择 BGA…")) { studio.choose("bga") }
                Button { studio.setVisualPath("bga","") } label: { Image(systemName:"xmark.circle") }.help(tr("清除 BGA")).disabled(studio.bgaPath.isEmpty)
            }
            HStack {
                Toggle(tr("循环"),isOn:$studio.bgaLoop)
                Text(tr("偏移（秒）")); TextField(tr("0"),value:$studio.bgaOffset,format:.number).frame(width:85).help(tr("负数提前播放"))
            }
            HStack {
                Toggle(tr("Layer"),isOn:$studio.useLayer).frame(width:70,alignment:.leading)
                TextField(tr("选择或输入 Layer 路径"),text:Binding(get:{ studio.layerPath },set:{ studio.layerPath = $0; studio.useLayer = !$0.isEmpty }))
                    .textFieldStyle(.roundedBorder).onSubmit { studio.setVisualPath("layer",studio.layerPath) }
                Button(tr("选择 Layer…")) { studio.choose("layer") }
                Button { studio.setVisualPath("layer","") } label: { Image(systemName:"xmark.circle") }.help(tr("清除 Layer")).disabled(studio.layerPath.isEmpty)
            }
            HStack {
                Toggle(tr("循环"),isOn:$studio.layerLoop).disabled(studio.layerAnimation == -2)
                Text(tr("偏移（秒）")); TextField(tr("0"),value:$studio.layerOffset,format:.number).frame(width:85)
                if studio.useLayer && !studio.layerChoices.isEmpty {
                    Picker(tr("Layer 动画"),selection:$studio.layerAnimation) { ForEach(studio.layerChoices) { Text($0.id == -2 ? tr($0.name) : $0.name).tag($0.id) } }
                }
                Toggle(tr("黑色透明"),isOn:$studio.blackKey)
            }
            HStack {
                Picker(tr("分辨率"),selection:$studio.resolution) {
                    Text(tr("480p")).tag("480p"); Text(tr("720p")).tag("720p"); Text(tr("1080p")).tag("1080p")
                }
                Picker(tr("帧率"),selection:$studio.fps) { Text(tr("60 FPS")).tag(60); Text(tr("120 FPS")).tag(120) }
            }
            SongLayerSettings(studio:studio,previewOnly:false)
        }
    }
}

struct SongPreviewControls: View {
    @ObservedObject var studio: SongStudio
    @ObservedObject var model: ViewerModel
    var embedded = false

    @ViewBuilder var body: some View {
        if embedded {
            VStack(alignment:.leading,spacing:9) {
                HStack {
                    Text(tr("完整乐曲预览")).font(.headline)
                    Spacer()
                    SongKeysoundListButton(studio:studio)
                }
                choices.disabled(studio.busy)
                HStack {
                    AudioRatePicker(player:studio.player)
                    if studio.busy { ProgressView().controlSize(.mini) }
                    Text(tr(studio.status)).font(.caption).lineLimit(2).textSelection(.enabled)
                    Spacer(minLength:0)
                    if studio.busy { Button(tr("取消处理"),action:studio.cancel) }
                }
            }
        } else { choices }
    }

    @ViewBuilder private var choices: some View {
        if let info = studio.info {
            HStack {
                Picker(tr("谱面"),selection:$studio.chart) { ForEach(info.charts) { Text(tr($0.name)).tag($0.id) } }
                Button { studio.choose("chart") } label: {
                    if studio.isSDVX || embedded { Image(systemName:"folder") } else { Text(tr("选择谱面…")) }
                }.help(tr("选择谱面…"))
                Toggle(tr("谱面预览"),isOn:$studio.showChart).toggleStyle(.checkbox)
                    .disabled(studio.chart < 0).fixedSize().accessibilityIdentifier("song.chart")
                if studio.isSDVX { Toggle(tr("循环"),isOn:$model.loop).toggleStyle(.checkbox).fixedSize() }
            }
            if studio.isSDVX && !studio.showChart {
                Toggle(tr("谱面音效"),isOn:$studio.sdvxEffects).toggleStyle(.checkbox)
                    .help(tr("FX 键和激光音效")).accessibilityIdentifier("chart.audioFX")
            }
            if info.needs_chart { Text(tr("需要配套 .1 谱面")).font(.caption).foregroundStyle(.secondary) }
        }
        if !studio.isSDVX { HStack {
            Button(tr("全部")) {
                let all = (studio.bgaPath.isEmpty || studio.useBGA) && (studio.layerPath.isEmpty || studio.useLayer)
                studio.useBGA = !all && !studio.bgaPath.isEmpty
                studio.useLayer = !all && !studio.layerPath.isEmpty
            }.disabled(studio.bgaPath.isEmpty && studio.layerPath.isEmpty)
            Toggle(tr("BGA"),isOn:$studio.useBGA).disabled(studio.bgaPath.isEmpty)
            Toggle(tr("Layer"),isOn:$studio.useLayer).disabled(studio.layerPath.isEmpty)
            Toggle(tr("循环"),isOn:$model.loop)
            Spacer()
            Menu(tr("选择素材")) {
                Button(tr("BGA…")) { studio.choose("bga") }
                Button(tr("Layer…")) { studio.choose("layer") }
                if studio.useLayer {
                    Divider()
                    Toggle(tr("黑色透明"),isOn:$studio.blackKey)
                }
            }
        }.toggleStyle(.checkbox) }
        if studio.useLayer && !studio.layerChoices.isEmpty {
            HStack {
                Picker(tr("Layer"),selection:$studio.layerAnimation) { ForEach(studio.layerChoices) { Text($0.id == -2 ? tr($0.name) : $0.name).tag($0.id) } }
                if studio.poorDuration > 0 { Button("POOR",action:studio.previewPOOR) }
            }
            SongLayerSettings(studio:studio,previewOnly:true)
        }
    }
}

private struct SongLayerSettings: View {
    @ObservedObject var studio: SongStudio
    let previewOnly: Bool
    var body: some View {
        HStack {
            if !studio.layerStates.isEmpty {
                Picker(tr("状态"),selection:$studio.layerState) { ForEach(studio.layerStates) { Text(tr($0.name)).tag($0.id) } }
                if studio.hasLayerGauge {
                    let gauge = previewOnly ? Binding(get:{ studio.liveGauge ?? studio.layerGauge },
                                                      set:{ studio.setLiveGauge($0) }) : $studio.layerGauge
                    Text(tr("血量"));Slider(value:gauge,in:0...100,step:1).frame(maxWidth:150)
                    if previewOnly && studio.liveGauge == nil {
                        Text(tr("自动")).foregroundStyle(.secondary)
                    } else {
                        Text("\(Int(gauge.wrappedValue))%").monospacedDigit().frame(width:40)
                        if previewOnly { Button(tr("自动")) { studio.setLiveGauge(nil) } }
                    }
                }
            }
        }
    }
}

struct SongKeysoundListButton: View {
    @ObservedObject var studio: SongStudio
    @State private var showingList = false
    @FocusState private var noteFocused: Bool

    var body: some View {
        Button(tr("素材列表")) { showingList.toggle() }
            .disabled(studio.busy || studio.chart < 0)
            .accessibilityIdentifier("song.keysounds")
            .popover(isPresented:$showingList) {
                VStack(alignment:.leading,spacing:10) {
                    HStack {
                        TextField(tr("Note 序号"),text:$studio.noteNumber)
                            .textFieldStyle(.roundedBorder).focused($noteFocused)
                            .onSubmit(studio.findKeysound)
                        Button(tr("查找键音"),action:studio.findKeysound)
                            .disabled(studio.busy || studio.keysoundBusy ||
                                      (Int(studio.noteNumber.trimmingCharacters(in:.whitespacesAndNewlines)) ?? 0) <= 0)
                        if studio.keysoundBusy { ProgressView().controlSize(.small) }
                    }
                    if let key = studio.keysound {
                        HStack {
                            VStack(alignment:.leading,spacing:3) {
                                Text(key.name).lineLimit(2).textSelection(.enabled)
                                Text("#\(key.sample) · \(key.seconds, specifier:"%.3f") s")
                                    .font(.caption.monospacedDigit()).foregroundStyle(.secondary)
                            }
                            Spacer()
                            Button(tr("试听键音"),action:studio.playKeysound)
                        }
                    }
                }.padding(12).frame(width:330)
                    .onAppear { noteFocused = true }
            }
    }
}

struct SongPicture: View {
    @ObservedObject var image: SongPreviewImage
    var body: some View {
        Color.black.overlay {
            if let frame = image.frame { Image(nsImage:frame).resizable().scaledToFit() }
        }.frame(minHeight:112,maxHeight:.infinity).accessibilityHidden(true)
    }
}

struct AudioRatePicker: View {
    static let rates: [Float] = [0.5, 0.75, 1, 1.25, 2]
    let player: AVPlayer
    @State private var rate: Float

    init(player: AVPlayer) {
        self.player = player
        _rate = State(initialValue:player.defaultRate)
    }

    static func apply(_ rate: Float, to player: AVPlayer) {
        let playing = player.rate != 0
        player.defaultRate = rate
        if playing { player.rate = rate }
    }

    var body: some View {
        Picker(tr("音频倍速"), selection:Binding(get:{ rate },set:{ value in
            rate = value
            Self.apply(value,to:player)
        })) {
            ForEach(Self.rates, id:\.self) { value in
                Text(verbatim:"\(value)×").tag(value)
            }
        }
        .labelsHidden().frame(width:78).help(tr("音频倍速"))
        .onReceive(player.publisher(for:\.defaultRate).removeDuplicates()) { rate = $0 }
    }
}

struct NativeMediaPlayer: NSViewRepresentable {
    let player: AVPlayer
    func makeNSView(context: Context) -> AVPlayerView {
        let view = AVPlayerView()
        view.controlsStyle = .inline
        view.videoGravity = .resizeAspect
        view.updatesNowPlayingInfoCenter = false
        // Replacing AVKit's speed menu can reset an attached player to 1×.
        // Configure it before attaching the shared song player in updateNSView.
        view.speeds = AudioRatePicker.rates.map { AVPlaybackSpeed(rate:$0,localizedName:"\($0)×") }
        return view
    }
    func updateNSView(_ view: AVPlayerView, context: Context) {
        guard view.player !== player else { return }
        let speed = player.defaultRate
        view.player = player
        if player.defaultRate != speed { AudioRatePicker.apply(speed,to:player) }
    }
    static func dismantleNSView(_ view: AVPlayerView, coordinator: ()) {
        view.player = nil
    }
}

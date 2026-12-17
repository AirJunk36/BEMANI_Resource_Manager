import AppKit
import AVFoundation
import QuartzCore
import SwiftUI
import UniformTypeIdentifiers

struct SongVisuals: Decodable {
    let title: String
    let bga_path: String?
    let layer_path: String?
    let bga_offset: Double
    let layer_animation: String
}
struct LayerChoice: Decodable, Identifiable { let id: Int; let name: String }
struct LayerState: Decodable, Identifiable { let id: String; let name: String }
struct LayerChoices: Decodable { let animations: [LayerChoice]; let selected: Int; let states: [LayerState]?;let gauge: Bool? }
struct RelatedSong: Decodable, Identifiable { let id: String; let name: String; let path: String; let working_path: String? }
struct RelatedSongs: Decodable { let songs: [RelatedSong] }
struct SongKeysound: Decodable {
    let path: String
    let name: String
    let sample: Int
    let seconds: Double
    let total: Int
}

@MainActor
final class SongPreviewImage: ObservableObject {
    @Published var frame: NSImage?
}

@MainActor
final class SongStudio: NSObject, ObservableObject {
    let model: ViewerModel
    let player = AVPlayer()
    weak var clipTransport: SDVXClipTransport?
    let previewImage = SongPreviewImage()
    let originalAsset: AssetItem?
    @Published var originalAudio = false
    @Published var originalName = ""
    var canPreview: Bool { originalAudio ? originalAsset != nil && !originalName.isEmpty : chart >= 0 }
    @Published var info: SongInfo?
    @Published var bank = ""
    @Published var chart = -1
    @Published var chartPath: String?
    @Published var showChart = false
    let chartPreferences = ChartPreferences()
    @Published private(set) var chartData: ChartTimeline?
    @Published private(set) var chartError = ""
    @Published var sdvxEffects = true
    @Published private var audioRun: SDVXAudioRun?
    func syncAudioRun(_ display: ChartTuning.Display) {
        let next = SDVXAudioRun(display)
        if audioRun != next { audioRun = next }
    }
    @Published var bgaPath = ""
    @Published var layerPath = ""
    @Published var useBGA = false
    @Published var useLayer = false
    @Published var bgaOffset = 0.0
    @Published var layerOffset = 0.0
    @Published var bgaLoop = true
    @Published var layerLoop = false
    @Published var blackKey = false
    @Published var layerChoices: [LayerChoice] = []
    @Published var layerAnimation = -1
    @Published var layerStates: [LayerState] = []
    @Published var layerState = "clear"
    @Published var layerGauge = 100.0
    @Published var hasLayerGauge = false
    @Published var resolution = "720p"
    @Published var fps = 60
    @Published var videoMode = false
    @Published var busy = false
    @Published var status = ""
    @Published var title = "乐曲"
    @Published var songs: [RelatedSong] = []
    @Published var songPath = ""
    @Published var noteNumber = ""
    @Published var keysound: SongKeysound?
    @Published var keysoundBusy = false
    @Published private(set) var poorDuration = 0.0
    @Published private(set) var liveGauge: Double?
    private var loadedSongPath = ""
    private var loadedLayerPath = ""
    private var preferredLayer = ""
    private var core: BackgroundCore?
    private var task: Task<Void,Never>?
    private var audioSelectionLoaded: [String]?
    private var visualClock: CADisplayLink?
    private var poorStarted: CFTimeInterval?
    private var visualRevision = 0
    private var visualReady = false
    private var frameBusy = false
    private var framePending = false
    private var seekPending = false
    private let frameReader = RawFrameReader()
    private let keysoundPlayer = AVPlayer()

    var isSDVX: Bool { info.map { $0.sdvx == true } ?? (model.package?.sdvx_song == true) }
    var audioSelection: [String] { [songPath, chartPath ?? "", bank, String(chart), isSDVX && sdvxEffects ? audioRun?.key ?? "fx" : ""] }
    var chartSelection: [String] { showChart && chart >= 0 ? Array(audioSelection.dropLast()) : [] }
    var showsVisuals: Bool { !originalAudio && (useBGA && !bgaPath.isEmpty || useLayer && !layerPath.isEmpty) }
    var visualSelection: [String] {
        audioSelection + [useBGA ? bgaPath : "", useLayer ? layerPath : "", model.renderMode,
                          String(layerAnimation == -1 ? -2 : layerAnimation), layerState, String(blackKey)]
    }

    init(model: ViewerModel) {
        self.model = model
        originalAsset = model.asset?.kind == "音频" ? model.asset : nil
        super.init()
        let source=URL(fileURLWithPath:model.package?.path ?? "")
        let voiceBank=source.pathExtension.lowercased()=="s3p" && !FileManager.default.fileExists(atPath:source.deletingPathExtension().appendingPathExtension("1").path)
        originalAudio = originalAsset != nil && (!model.canExportSong || voiceBank)
    }
    func changeAudioSource() { cancel(); videoMode = false; load() }
    func cancel() {
        task?.cancel(); player.pause(); player.replaceCurrentItem(with:nil)
        keysoundPlayer.pause(); keysoundPlayer.replaceCurrentItem(with:nil)
        keysound = nil; audioSelectionLoaded = nil
        showChart = false; chartData = nil; chartError = ""
        visualClock?.invalidate(); visualClock = nil
        poorDuration = 0; poorStarted = nil; seekPending = false; liveGauge = nil
        visualRevision += 1; visualReady = false; previewImage.frame = nil
        core?.stop(); core = nil; busy = false; status = "已取消"
        model.mediaControls.refresh()
    }
    private func connect() async throws -> BackgroundCore {
        if let core { return core }
        let context = try await model.request("export_context")
        try Task.checkCancellation()
        let result = try BackgroundCore(home:model.home,context:context); core = result
        try await result.open()
        if !songPath.isEmpty {
            try await result.openSong(path:songPath,workingPath:songs.first(where: { $0.path == songPath })?.working_path)
        }
        return result
    }
    private func run(_ message: String, operation: @escaping @MainActor () async throws -> Void) {
        guard !busy else { return }
        busy = true; status = message
        task = Task {
            do { try await operation() }
            catch {
                if !Task.isCancelled {
                    status = error.localizedDescription
                    if core?.backend.process.isRunning == false { core?.stop(); core = nil }
                }
            }
            if !Task.isCancelled {
                busy = false
                drawVisualFrame()
            }
        }
    }
    private func arguments() -> [String:Any] {
        var args: [String:Any] = ["chart":chart]
        if !bank.isEmpty { args["bank"] = bank }
        if let chartPath { args["chart_path"] = chartPath }
        if isSDVX {
            args["sdvx_fx"] = sdvxEffects
            if sdvxEffects, let audioRun { args["sdvx_run"] = audioRun.request }
        }
        return args
    }
    private func options() -> [String:Any] {
        var result: [String:Any] = ["resolution":resolution,"fps":fps,"renderer":model.renderMode,
            "bga_offset":bgaOffset,"layer_offset":layerOffset,"bga_loop":bgaLoop,"layer_loop":layerLoop,"layer_black_key":blackKey,
            "layer_animation":layerAnimation,"layer_state":layerState,"layer_gauge":layerGauge]
        if useBGA && !bgaPath.isEmpty { result["bga_path"] = bgaPath }
        if useLayer && !layerPath.isEmpty { result["layer_path"] = layerPath }
        return result
    }
    private func updateInfo(_ worker: BackgroundCore) async throws {
        let result = try await worker.decoded(SongInfo.self,"song_info",arguments())
        info = result; bank = result.bank
        if !result.charts.contains(where: { $0.id == chart }) {
            chart = result.default_chart ?? result.charts.first(where: { $0.id == 1 })?.id ?? result.charts.first?.id ?? -1
        }
    }
    private func updateLayer(_ worker: BackgroundCore, preferred: String = "") async throws {
        guard !layerPath.isEmpty else { layerChoices = []; layerAnimation = -1; return }
        let result = try await worker.decoded(LayerChoices.self,"layer_info",["path":layerPath,"preferred":preferred])
        layerChoices = result.animations; layerAnimation = result.selected; loadedLayerPath = layerPath
        layerStates=result.states ?? [];hasLayerGauge=result.gauge ?? false
        if !layerStates.contains(where:{$0.id==layerState}) { layerState=layerStates.first?.id ?? "clear" }
    }
    func load(preview: Bool = false) {
        if !preview, model.isSongPreview, let source = model.mediaControls.studio,
           source !== self, source.isSDVX {
            chart = source.chart
            chartPath = source.chartPath
            sdvxEffects = source.sdvxEffects
            audioRun = source.audioRun
        }
        if originalAudio, let originalAsset {
            run("正在读取音频…") { [self] in
                let result = try await model.request("audio_export_info", ["asset": originalAsset.id])
                originalName = result["name"] as? String ?? ""
                if preview {
                    let result = try await model.decodedRequest(PreviewInfo.self,"asset",["asset":originalAsset.id])
                    if let path = result.path { player.replaceCurrentItem(with:AVPlayerItem(url:URL(fileURLWithPath:path))) }
                }
                title = originalAsset.name; status = "就绪"
                model.mediaControls.refresh()
            }
            return
        }
        run("正在读取乐曲…") { [self] in
            let worker = try await connect()
            if !model.canExportSong {
                songs = try await worker.decoded(RelatedSongs.self,"related_songs").songs
                guard let first = songs.first else { status = "未找到对应乐曲，请选择音频包"; return }
                songPath = first.path
                try await worker.openSong(path:first.path,workingPath:first.working_path); loadedSongPath = first.path
            }
            try await loadVisuals(worker)
            if preview {
                useBGA = false; useLayer = false
                if chart >= 0 {
                    status = try await loadPreviewAudio(worker) ?? "就绪"
                }
            }
        }
    }
    private func loadVisuals(_ worker: BackgroundCore) async throws {
            try await updateInfo(worker)
            let visuals = try await worker.decoded(SongVisuals.self,"song_visuals")
            title = visuals.title.isEmpty ? "乐曲" : visuals.title
            bgaPath = visuals.bga_path ?? ""; layerPath = visuals.layer_path ?? ""
            useBGA = !bgaPath.isEmpty; useLayer = !layerPath.isEmpty; bgaOffset = visuals.bga_offset
            bgaLoop = !URL(fileURLWithPath:bgaPath).deletingPathExtension().lastPathComponent.allSatisfy(\.isNumber)
            preferredLayer = visuals.layer_animation; loadedLayerPath = ""; layerChoices = []; layerAnimation = -1; layerOffset = 0
            if videoMode { try await updateLayer(worker,preferred:preferredLayer) }
            status = "就绪"
    }
    func songChanged() {
        guard !songPath.isEmpty, songPath != loadedSongPath else { return }
        player.pause(); player.replaceCurrentItem(with:nil)
        run("正在读取乐曲…") { [self] in
            let worker = try await connect()
            try await worker.openSong(path:songPath,workingPath:songs.first(where: { $0.path == songPath })?.working_path)
            loadedSongPath = songPath; bank = ""; chart = -1
            try await loadVisuals(worker)
        }
    }
    func chooseSong() {
        let panel = NSOpenPanel(); panel.canChooseDirectories = false; panel.title = tr("选择歌曲音频包")
        guard panel.runModal() == .OK, let url = panel.url else { return }
        if !songs.isEmpty && !songs.contains(where: { $0.path == url.path }) {
            songs.append(RelatedSong(id:url.path,name:url.lastPathComponent,path:url.path,working_path:nil))
        }
        songPath = url.path; songChanged()
    }
    func refresh() {
        run("正在读取谱面…") { [self] in let worker = try await connect(); try await updateInfo(worker); status = "就绪" }
    }
    func chartChanged() {
        keysound = nil
        keysoundPlayer.pause()
        if let recommended = info?.charts.first(where: { $0.id == chart })?.bank, recommended != bank { bank = recommended }
    }
    func choose(_ kind: String) {
        let panel = NSOpenPanel(); panel.canChooseDirectories = false
        panel.title = tr(kind == "chart" ? (isSDVX ? "请选择 VOX 谱面" : "选择配套 .1 谱面") : kind == "bga" ? "选择 BGA" : "选择 Layer")
        if kind == "chart", isSDVX, let vox = UTType(filenameExtension:"vox") { panel.allowedContentTypes = [vox] }
        guard panel.runModal() == .OK, let url = panel.url else { return }
        if kind == "chart" { chartPath = url.path; refresh() }
        else { setVisualPath(kind,url.path) }
    }
    func setVisualPath(_ kind: String, _ path: String) {
        let path = (path.trimmingCharacters(in:.whitespacesAndNewlines) as NSString).expandingTildeInPath
        if kind == "bga" { bgaPath = path; useBGA = !path.isEmpty }
        else { layerPath = path; useLayer = !path.isEmpty; preferredLayer = ""; loadedLayerPath = ""; layerChoices = []; layerAnimation = -1; liveGauge = nil; prepareLayer() }
    }
    func prepareLayer() {
        guard videoMode, useLayer, !layerPath.isEmpty, loadedLayerPath != layerPath else { return }
        run("正在读取 Layer…") { [self] in let worker = try await connect(); try await updateLayer(worker,preferred:preferredLayer); status = "就绪" }
    }
    private func videoArguments(_ worker: BackgroundCore) async throws -> [String:Any] {
        bgaPath = (bgaPath.trimmingCharacters(in:.whitespacesAndNewlines) as NSString).expandingTildeInPath
        layerPath = (layerPath.trimmingCharacters(in:.whitespacesAndNewlines) as NSString).expandingTildeInPath
        if useLayer && !layerPath.isEmpty && (loadedLayerPath != layerPath || layerAnimation == -1) {
            try await updateLayer(worker,preferred:preferredLayer)
        }
        return options()
    }
    func chartMovieInput(_ display:ChartTuning.Display) async throws -> (Backend,[String:Any]) {
        guard !busy else { throw BackendError(message:"正在准备预览…") }
        let worker = try await connect()
        var args = arguments()
        args["context_path"] = worker.context["context_path"]
        if isSDVX {
            args["sdvx_run"] = sdvxEffects ? SDVXAudioRun(display)?.request : nil
        } else if showsVisuals {
            args["options"] = try await videoArguments(worker)
            args["gauge"] = liveGauge
        }
        return (worker.backend,args)
    }

    private func loadPreviewAudio(_ worker: BackgroundCore) async throws -> String? {
        let selection = audioSelection
        let result = try await worker.decoded(PreviewInfo.self,"prepare_song",arguments())
        guard let path = result.path else { throw BackendError(message:"预览未生成") }
        player.replaceCurrentItem(with:AVPlayerItem(url:URL(fileURLWithPath:path)))
        audioSelectionLoaded = selection
        model.mediaControls.refresh()
        return result.warnings?.first
    }
    func preview(autoplay: Bool = true) {
        guard !busy else { return }
        if let clipTransport, clipTransport.active, audioSelectionLoaded == audioSelection {
            if autoplay { clipTransport.setPaused(false) }
            return
        }
        if player.currentItem != nil && (originalAudio || audioSelectionLoaded == audioSelection) {
            if autoplay { player.play() }
            status = autoplay ? "播放中" : "就绪"
            return
        }
        let keepTime = isSDVX && audioSelectionLoaded?.dropLast() == audioSelection.dropLast()
        let position = keepTime ? player.currentTime() : .zero
        player.pause()
        run("正在准备预览…") { [self] in
            let warning: String?
            if originalAudio, let originalAsset {
                let result = try await model.decodedRequest(PreviewInfo.self,"asset",["asset":originalAsset.id])
                guard let path = result.path else { throw BackendError(message:"预览未生成") }
                player.replaceCurrentItem(with:AVPlayerItem(url:URL(fileURLWithPath:path)))
                warning = nil
            } else {
                warning = try await loadPreviewAudio(connect())
            }
            if position.isNumeric && position.seconds > 0 {
                await player.seek(to:position,toleranceBefore:.zero,toleranceAfter:.zero)
            }
            if autoplay { player.play() }
            status = warning ?? (autoplay ? "播放中" : "就绪")
            model.mediaControls.refresh()
        }
    }
    func refreshPreviewAudio() async {
        do {
            if isSDVX && audioSelectionLoaded != nil {
                try await Task.sleep(for:.milliseconds(190))
                while clipTransport?.active == true && audioSelectionLoaded?.dropLast() == audioSelection.dropLast() {
                    try await Task.sleep(for:.milliseconds(100))
                }
            }
            try await waitForStudio()
            guard canPreview, !originalAudio, audioSelectionLoaded != audioSelection else { return }
            keysound = nil
            keysoundPlayer.pause()
            preview(autoplay:player.rate > 0)
        } catch {}
    }
    private func waitForStudio() async throws {
        try await Task.sleep(for:.milliseconds(40))
        while busy { try await Task.sleep(for:.milliseconds(30)) }
        try Task.checkCancellation()
    }
    func refreshChart() async {
        let selection = chartSelection
        chartData = nil; chartError = ""
        guard !selection.isEmpty else { return }
        do {
            try await waitForStudio()
            guard selection == chartSelection, let worker = core else { return }
            let result = try await worker.decoded(ChartTimeline.self,"chart_preview",arguments())
            guard !Task.isCancelled, selection == chartSelection, core === worker else { return }
            result.home = model.home
            result.skinCore = worker.backend
            chartData = result
        } catch {
            if !Task.isCancelled && selection == chartSelection { chartError = error.localizedDescription }
        }
    }
    func refreshVisuals() async {
        visualRevision += 1
        let revision = visualRevision
        let visible = showsVisuals
        visualReady = false
        poorDuration = 0; poorStarted = nil
        if !visible {
            visualClock?.invalidate(); visualClock = nil
            previewImage.frame = nil
        }
        do {
            try await waitForStudio()
            guard let worker = core, !visible || canPreview else { return }
            var args = arguments()
            args["options"] = visible ? try await videoArguments(worker) : [:] as [String:Any]
            try Task.checkCancellation()
            guard visualRevision == revision else { return }
            let result = try await worker.request("open_song_visual",args)
            guard visualRevision == revision else { return }
            if visible, let end = result["outcome_end"] as? Double, end > 0 {
                try await extendAudio(to:end,revision:revision)
            }
            guard visualRevision == revision else { return }
            visualReady = visible
            poorDuration = result["poor_duration"] as? Double ?? 0
            if visible { startVisualClock() }
            drawVisualFrame()
        } catch {
            if !Task.isCancelled && visualRevision == revision {
                previewImage.frame = nil
                status = error.localizedDescription
            }
        }
    }
    private func extendAudio(to seconds: Double, revision: Int) async throws {
        guard let item = player.currentItem else { return }
        let asset = item.asset
        let duration = try await asset.load(.duration)
        guard duration.isNumeric, duration.seconds < seconds,
              let track = try await asset.loadTracks(withMediaType:.audio).first else { return }
        guard visualRevision == revision, player.currentItem === item else { return }
        let composition = AVMutableComposition()
        guard let audio = composition.addMutableTrack(withMediaType:.audio,preferredTrackID:kCMPersistentTrackID_Invalid) else { return }
        try audio.insertTimeRange(CMTimeRange(start:.zero,duration:duration),of:track,at:.zero)
        let end = CMTime(seconds:seconds,preferredTimescale:600)
        composition.insertEmptyTimeRange(CMTimeRange(start:duration,end:end))
        let position = player.currentTime(), playing = player.rate > 0
        player.replaceCurrentItem(with:AVPlayerItem(asset:composition))
        await player.seek(to:position,toleranceBefore:.zero,toleranceAfter:.zero)
        if playing && visualRevision == revision { player.play() }
    }
    private func startVisualClock() {
        guard visualClock == nil else { return }
        let selector = #selector(visualTick)
        let clock = NSApp.keyWindow?.displayLink(target:self,selector:selector)
            ?? NSScreen.main?.displayLink(target:self,selector:selector)
        clock?.preferredFrameRateRange = CAFrameRateRange(minimum:30,maximum:60,preferred:60)
        clock?.add(to:.main,forMode:.common)
        visualClock = clock
    }
    @objc private func visualTick() {
        if player.rate != 0 || poorStarted != nil { drawVisualFrame() }
    }
    func previewPOOR() {
        guard visualReady, poorDuration > 0 else { return }
        poorStarted = CACurrentMediaTime()
        drawVisualFrame()
    }
    func setLiveGauge(_ value: Double?) {
        liveGauge = value
        drawVisualFrame()
    }
    func drawVisualFrame(seek: Bool = false) {
        guard visualReady, !busy, let worker = core else { return }
        seekPending = seekPending || seek
        if frameBusy { framePending = true; return }
        let seconds = player.currentTime().seconds
        guard seconds.isFinite else { return }
        var args: [String:Any] = ["seconds":seconds,"seek":seekPending]
        seekPending = false
        if let liveGauge { args["gauge"] = liveGauge }
        if let poorStarted {
            let elapsed = CACurrentMediaTime() - poorStarted
            if elapsed < poorDuration { args["poor_seconds"] = elapsed }
            else { self.poorStarted = nil }
        }
        frameBusy = true
        let revision = visualRevision
        Task { [weak self] in
            guard let self else { return }
            defer {
                frameBusy = false
                if framePending {
                    framePending = false
                    drawVisualFrame()
                }
            }
            do {
                let result = try await worker.request("song_visual_frame",args)
                guard visualRevision == revision, visualReady, !seekPending,
                      result["kind"] as? String == "raw" else { return }
                previewImage.frame = try frameReader.image(decode(PreviewInfo.self,result))
            } catch {
                if visualRevision == revision { visualReady = false; status = error.localizedDescription }
            }
        }
    }
    func findKeysound() {
        guard !busy, !keysoundBusy, let worker = core,
              let number = Int(noteNumber.trimmingCharacters(in:.whitespacesAndNewlines)), number > 0 else { return }
        let selection = audioSelection
        var args = arguments()
        args["note"] = number
        keysoundBusy = true
        keysound = nil
        Task {
            defer { keysoundBusy = false }
            do {
                let result = try await worker.decoded(SongKeysound.self,"song_keysound",args)
                guard core === worker, audioSelection == selection else { return }
                keysound = result
                playKeysound()
            } catch {
                if core === worker, audioSelection == selection { status = error.localizedDescription }
            }
        }
    }
    func playKeysound() {
        guard let keysound else { return }
        player.pause()
        keysoundPlayer.replaceCurrentItem(with:AVPlayerItem(url:URL(fileURLWithPath:keysound.path)))
        keysoundPlayer.play()
        status = "就绪"
    }
    func export(video: Bool, gif: Bool = false) {
        if originalAudio, let originalAsset {
            let panel = NSSavePanel(); panel.title = tr("导出原音频"); panel.canCreateDirectories = true
            panel.nameFieldStringValue = originalName
            guard panel.runModal() == .OK, let target = panel.url else { return }
            exportOriginal(to:target,asset:originalAsset)
            return
        }
        let panel = NSSavePanel(); panel.title = tr(gif ? "导出乐曲 GIF" : video ? "导出乐曲 MP4" : "导出整曲 WAV")
        panel.allowedContentTypes = gif ? [.gif] : video ? [.mpeg4Movie] : [.wav]; panel.canCreateDirectories = true
        let base = !songPath.isEmpty ? URL(fileURLWithPath:songPath).deletingPathExtension().lastPathComponent : model.package.map { URL(fileURLWithPath:$0.path).deletingPathExtension().lastPathComponent } ?? "song"
        let name = info?.charts.first(where: { $0.id == chart })?.name.replacingOccurrences(of:" ",with:"_") ?? ""
        let replaced=core?.context["modified"] as? Bool ?? model.modified
        panel.nameFieldStringValue = "\(exportName(base+"_"+name,fallback:"song",replaced:replaced)).\(gif ? "gif" : video ? "mp4" : "wav")"
        guard panel.runModal() == .OK, let target = panel.url else { return }
        player.pause()
        run(gif ? "正在导出 GIF…" : video ? "正在合成 MP4…" : "正在合成歌曲…") { [self] in
            let worker = try await connect(); var args = arguments(); args["target"] = target.path
            if video { args["options"] = try await videoArguments(worker) }
            _ = try await worker.request(gif ? "export_song_gif" : video ? "export_song_movie" : "export_song",args)
            status = "已导出：\(target.path)"; model.status = status
        }
    }
    func exportOriginal(to target: URL, asset: AssetItem? = nil) {
        guard let selected = asset ?? originalAsset else { return }
        run("正在导出…") { [self] in
            _ = try await model.request("export",["kind":"audio_original","asset":selected.id,"target":target.path])
            status = "已导出：\(target.path)"; model.status = status
        }
    }
}

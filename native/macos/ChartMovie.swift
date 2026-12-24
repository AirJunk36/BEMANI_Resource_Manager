import AppKit
import AVFoundation
import SwiftUI
import UniformTypeIdentifiers

@MainActor
enum ChartMovieSource {
    case song(SongStudio)
    case bms(BmsPreviewSession,String)

    var name: String {
        switch self {
        case let .song(studio):
            let path = studio.songPath.isEmpty ? studio.model.package?.path ?? "" : studio.songPath
            let label = studio.info?.charts.first { $0.id == studio.chart }?.name ?? ""
            let stem = URL(fileURLWithPath:path).deletingPathExtension().lastPathComponent
            return exportName(stem+"_"+label+"_chart",fallback:"chart",replaced:studio.model.modified)
        case let .bms(_,path):
            return exportName(URL(fileURLWithPath:path).deletingPathExtension().lastPathComponent+"_chart",fallback:"chart",replaced:false)
        }
    }

    func input(_ display: ChartTuning.Display) async throws -> (Backend,[String:Any]) {
        switch self {
        case let .song(studio): return try await studio.chartMovieInput(display)
        case let .bms(session,path):
            guard let worker = session.worker else { throw BackendError(message:"预览未生成") }
            return (worker,["bms_source":path])
        }
    }
}

// A separate canvas uses the preview's projection, atlases and simulated run,
// without installing display links, seeking the player or capturing the window.
@MainActor
enum ChartMovie {
    static func render(_ data:ChartTimeline, tuning:ChartTuning, backend:Backend,
                       options:[String:Any], target:URL, size:Int, fps:Int, rate:Double,
                       progress:(Double)->Void) async throws {
        let canvas = ChartCanvas()
        let live = ChartLive(data.clock[0][2],tuning:tuning)
        let stage = data.sdvx ? SDVXStagePlayer() : nil
        canvas.configure(player:nil,timeline:data,tuning:tuning,live:live,stage:stage)
        defer { canvas.stop() }
        var args = options
        args["target"] = target.path
        args["size"] = size
        args["fps"] = fps
        args["rate"] = rate
        args["play_end"] = data.playEnd
        if let catalog = data.iidx, tuning.iidxStyle.slot != "off",
           let skin = try? await catalog.load(tuning.iidxStyle,backend:backend), IIDXPlayfield.available(skin,tuning) {
            canvas.setIIDX(skin)
            args["iidx_video"] = IIDXPlayfield.movieRects(skin,tuning)
        }
        if let stage {
            var assets = try await stage.movieOptions(tuning)
            if assets.isEmpty { assets["version"] = 0 }
            args["stage"] = assets
        }
        try Task.checkCancellation()
        let start = try await backend.request("chart_movie_open",args)
        guard let token = start["token"] as? String else { throw BackendError(message:"预览未生成") }
        do {
            try await draw(start,token:token,canvas:canvas,backend:backend,progress:progress)
            try Task.checkCancellation()
            _ = try await backend.request("chart_movie_finish",["token":token])
            progress(1)
        } catch {
            _ = try? await backend.request("chart_movie_cancel",["token":token])
            throw error
        }
    }

    private struct Frame: Sendable {
        let index: Int
        let time, sceneTime, lead: Double
        let background, foreground: PreviewInfo?

        init(_ packet: [String:Any], index: Int) throws {
            guard packet["index"] as? Int == index, let time = packet["time"] as? Double,
                  let lead = packet["lead"] as? Double else { throw BackendError(message:"预览帧顺序错误") }
            self.index = index
            self.time = time
            self.lead = lead
            sceneTime = packet["scene_time"] as? Double ?? time
            let art = packet["background"] as? [String:Any]
            background = try art.map { try decode(PreviewInfo.self,$0) }
            foreground = try (art?["foreground"] as? [String:Any]).map { try decode(PreviewInfo.self,$0) }
        }
    }

    private static func draw(_ start:[String:Any],token:String,canvas:ChartCanvas,backend:Backend,
                             progress:(Double)->Void) async throws {
        guard let path = start["path"] as? String, let count = start["frames"] as? Int,
              let length = start["duration"] as? Double, let width = start["width"] as? Int,
              let height = start["height"] as? Int, (1...1920).contains(width),
              (1...1920).contains(height), count > 0 else { throw BackendError(message:"预览帧格式无效") }
        let file = try FileHandle(forUpdating:URL(fileURLWithPath:path))
        defer { try? file.close() }
        let bytes = width*height*4
        guard try file.seekToEnd() == UInt64(2*bytes),
              let address = mmap(nil,2*bytes,PROT_READ | PROT_WRITE,MAP_SHARED,file.fileDescriptor,0),
              address != MAP_FAILED else { throw BackendError(message:"预览帧缓存大小无效") }
        defer { munmap(address,2*bytes) }
        let format = CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.premultipliedFirst.rawValue
        let scale = Double(height)/(canvas.stage == nil ? 540 : 768)
        canvas.frame = NSRect(x:0,y:0,width:Double(width)/scale,height:Double(height)/scale)
        let surfaces = try (0..<2).map { slot -> NSGraphicsContext in
            guard let context = CGContext(data:address.advanced(by:slot*bytes),width:width,height:height,
                                          bitsPerComponent:8,bytesPerRow:width*4,
                                          space:CGColorSpace(name:CGColorSpace.sRGB)!,bitmapInfo:format)
            else { throw BackendError(message:"预览帧格式无效") }
            context.translateBy(x:0,y:CGFloat(height))
            context.scaleBy(x:scale,y:-scale)
            return NSGraphicsContext(cgContext:context,flipped:true)
        }
        let reader = RawFrameReader()
        @MainActor @Sendable func paint(_ frame: Frame) async throws {
            try Task.checkCancellation()
            let graphics = surfaces[frame.index % 2]
            let context = graphics.cgContext
            let art = try frame.background.map(reader.image)
            let front = try frame.foreground.map(reader.image)
            await canvas.stage?.movieFrame(frame.sceneTime,background:art,foreground:front)
            canvas.selectMovieFrame(time:frame.time,sceneTime:frame.sceneTime,lead:frame.lead,length:length)
            autoreleasepool {
                NSGraphicsContext.saveGraphicsState()
                NSGraphicsContext.current = graphics
                context.saveGState()
                canvas.draw(canvas.bounds)
                context.restoreGState()
                NSGraphicsContext.restoreGraphicsState()
                context.flush()
            }
        }

        try await paint(Frame(start,index:0))
        var packet = start["next"] as? [String:Any] ?? [:]
        for index in 1..<count {
            try Task.checkCancellation()
            // Keep AppKit on the main actor while the worker reads the other slot.
            let current = try Frame(packet,index:index)
            async let drawing: Void = paint(current)
            packet = try await backend.request("chart_movie_frame",["token":token,"index":index-1])
            try await drawing
            if index % 10 == 0 { progress(Double(index)/Double(count)) }
        }
        _ = try await backend.request("chart_movie_frame",["token":token,"index":count-1])
    }
}

struct ChartMovieButton: View {
    let source: ChartMovieSource
    let player: AVPlayer
    let data: ChartTimeline
    let tuning: ChartTuning
    @State private var exporting = false
    var body: some View {
        Button { exporting = true } label: { Image(systemName:"square.and.arrow.up") }
            .help(tr("导出谱面预览…")).accessibilityIdentifier("chart.export")
            .sheet(isPresented:$exporting) {
                ChartMovieSheet(source:source,player:player,data:data,tuning:tuning)
            }
    }
}

struct ChartMovieSheet: View {
    let source: ChartMovieSource
    let player: AVPlayer
    let data: ChartTimeline
    let tuning: ChartTuning
    @Environment(\.dismiss) private var dismiss
    @AppStorage("chartMovieSize") private var size = 720
    @AppStorage("chartMovieFPS") private var fps = 60
    @State private var task: Task<Void,Never>?
    @State private var fraction = 0.0
    @State private var error = ""
    var body: some View {
        VStack(alignment:.leading,spacing:15) {
            Text(tr("导出谱面预览")).font(.title2.bold())
            HStack {
                Picker(tr("分辨率"),selection:$size) {
                    ForEach([480,720,1080],id:\.self) { n in
                        let w = n == 480 ? 854 : n*16/9
                        Text(verbatim:data.sdvx ? "\(n) × \(w)" : "\(w) × \(n)").tag(n)
                    }
                }
                Picker(tr("帧率"),selection:$fps) {
                    Text(verbatim:"60 fps").tag(60)
                    Text(verbatim:"120 fps").tag(120)
                }
            }.disabled(task != nil)
            if task != nil {
                HStack {
                    ProgressView(value:fraction)
                    Text(fraction,format:.percent.precision(.fractionLength(0))).monospacedDigit()
                }
            }
            if !error.isEmpty { Text(tr(error)).textSelection(.enabled).lineLimit(4) }
            HStack {
                Text(verbatim:"MP4 · H.264 / AAC · \(player.defaultRate.formatted())×").foregroundStyle(.secondary)
                Spacer()
                Button(tr("取消")) {
                    if let task { task.cancel() } else { dismiss() }
                }.keyboardShortcut(.cancelAction)
                Button(tr("导出 MP4…"),action:choose).disabled(task != nil).keyboardShortcut(.defaultAction)
            }
        }
        .padding(22).frame(width:462).interactiveDismissDisabled(task != nil)
        .onAppear {
            if case let .song(studio) = source { studio.clipTransport?.setPaused(true) }
            player.pause()
        }
        .onDisappear { task?.cancel() }
    }
    private func choose() {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.mpeg4Movie]
        panel.nameFieldStringValue = source.name+".mp4"
        panel.title = tr("导出谱面预览")
        guard panel.runModal() == .OK, let target = panel.url else { return }
        error = ""; fraction = 0
        task = Task { @MainActor in
            defer { task = nil }
            do {
                let (worker,args) = try await source.input(tuning.display)
                try await ChartMovie.render(data,tuning:tuning,backend:worker,options:args,target:target,
                                            size:size,fps:fps,rate:Double(player.defaultRate)) { fraction = $0 }
                if case let .song(studio) = source { studio.model.status = "已导出：\(target.path)" }
                dismiss()
            } catch {
                self.error = Task.isCancelled ? "已取消" : error.localizedDescription
            }
        }
    }
}

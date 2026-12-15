import AppKit
import AVFoundation
import SwiftUI

@main
@MainActor
struct MacChartPreviewSmoke {
    static func wait(_ name: String, _ ready: () -> Bool) async throws {
        for _ in 0..<1000 {
            if ready() { return }
            try await Task.sleep(for:.milliseconds(25))
        }
        fatalError("Timed out waiting for \(name)")
    }

    static func surface(_ view: NSView) -> ChartCanvas? {
        if let canvas = view as? ChartCanvas { return canvas }
        for child in view.subviews { if let found = surface(child) { return found } }
        return nil
    }

    static func main() async throws {
        NSApplication.shared.setActivationPolicy(.accessory)
        let old = AppLanguage.shared.code
        let model = ViewerModel()
        defer { AppLanguage.shared.code = old; model.mediaControls.stop(); model.backend?.stop() }
        await model.startup()
        let env = ProcessInfo.processInfo.environment
        let host = NSHostingView(rootView:AnyView(EmptyView()))
        let window = NSWindow(contentRect:NSRect(x:0,y:0,width:690,height:750),
                              styleMask:[.titled,.resizable],backing:.buffered,defer:false)
        window.isReleasedWhenClosed = false; window.contentView = host; window.orderBack(nil)
        defer { window.close() }
        func capture(_ name: String) async throws {
            try await Task.sleep(for:.milliseconds(180))
            host.layoutSubtreeIfNeeded(); window.displayIfNeeded()
            guard let folder = env["IIDX_LOCALIZATION_OUTPUT"] else { return }
            let image = host.bitmapImageRepForCachingDisplay(in:host.bounds)!
            host.cacheDisplay(in:host.bounds,to:image)
            try image.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:folder+"/chart-\(name).png"))
        }

        for isVox in [false,true] {
            AppLanguage.shared.code = isVox ? "zh-Hans" : "en"
            let path = isVox ? env["SDVX_GAME_ROOT"]! + "/data/music/2414_kacchronicle_floorlegends/2414_kacchronicle_floorlegends.s3v" :
                                env["IIDX_GAME_ROOT"]! + "/20_tricoro/data/sound/20032/20032.2dx"
            await model.open(path)
            model.selectedItem = "song"; await model.selectItem()
            let studio = SongStudio(model:model)
            studio.player.isMuted = true
            host.rootView = AnyView(SongExportView(studio:studio,previewOnly:true).background(Color(nsColor:.windowBackgroundColor)))
            try await wait("paused song") { !studio.busy && studio.player.currentItem?.status == .readyToPlay }
            let initialItem = studio.player.currentItem
            precondition(studio.chartData == nil && studio.player.rate == 0)
            studio.showChart = true
            try await wait("initial timeline") { studio.chartData != nil && surface(host) != nil }
            precondition(studio.player.currentItem === initialItem)
            precondition(studio.chartData?.layout == (isVox ? "sdvx" : "sp"))
            let target = isVox ? 5 : studio.info!.charts.first { $0.id >= 5 }!.id
            let previous = studio.chartData
            studio.chart = target
            try await wait("new chart and audio") {
                !studio.busy && studio.chartData != nil && studio.chartData !== previous &&
                studio.player.currentItem !== initialItem && studio.player.currentItem?.status == .readyToPlay
            }
            let chart = studio.chartData!
            precondition(chart.layout == (isVox ? "sdvx" : "dp"))
            let position = isVox ? chart.lasers.events[chart.lasers.events.count/2][0] - 1 : 42.0
            await studio.player.seek(to:CMTime(seconds:position,preferredTimescale:44100),toleranceBefore:.zero,toleranceAfter:.zero)
            try await wait("seek while paused") { abs((surface(host)?.position ?? 0) - position) < 0.02 }
            try await capture(chart.layout)
            studio.player.play()
            try await wait("advancing chart") { (surface(host)?.position ?? 0) > position + 0.4 }
            studio.player.pause()
            try await Task.sleep(for:.milliseconds(90))
            precondition(abs((surface(host)?.position ?? 0) - studio.player.currentTime().seconds) < 0.08)
            let item = studio.player.currentItem
            if !isVox && !studio.bgaPath.isEmpty {
                studio.useBGA = true
                try await wait("side by side chart") { studio.previewImage.frame != nil }
                try await capture("side")
            }
            studio.showChart = false
            try await wait("hidden chart") { studio.chartData == nil && surface(host) == nil }
            precondition(studio.player.currentItem === item || studio.useBGA)
            host.rootView = AnyView(EmptyView()); studio.cancel()
        }

        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at:folder,withIntermediateDirectories:true)
        defer { try? FileManager.default.removeItem(at:folder) }
        let path = folder.appendingPathComponent("demo.bms")
        try "#TITLE Demo\n#BPM 120\n#WAV01 key.wav\n#00001:01\n#00051:01000100\n#00112:0101\n"
            .write(to:path,atomically:true,encoding:.utf8)
        let format = AVAudioFormat(standardFormatWithSampleRate:44100,channels:1)!
        let buffer = AVAudioPCMBuffer(pcmFormat:format,frameCapacity:4410)!
        buffer.frameLength = 4410
        buffer.floatChannelData![0].initialize(repeating:0,count:4410)
        try AVAudioFile(forWriting:folder.appendingPathComponent("key.wav"),settings:format.settings).write(from:buffer)
        let session = BmsPreviewSession()
        await session.load(home:model.home,path:path.path)
        guard session.ready, let track = session.timeline?.notes else { fatalError(session.error) }
        precondition(track.visible(from:0.5,to:0.9).first == [0,1,1])
        session.stop()
        precondition(session.player.currentItem == nil)
        host.rootView = AnyView(BmsChartPreview(home:model.home,path:path.path))
        try await wait("BMS chart") { surface(host) != nil }
        try await capture("bms")
        host.rootView = AnyView(EmptyView())
        try await Task.sleep(for:.milliseconds(250))
        print("PASS: native IIDX SP/DP, SDVX lasers, BMS mixed audio, playback, pause and seek")
    }
}

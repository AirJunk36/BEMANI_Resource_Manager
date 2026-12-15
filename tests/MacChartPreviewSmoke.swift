import AppKit
import AVKit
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

    static func mediaView(_ view: NSView) -> AVPlayerView? {
        if let player = view as? AVPlayerView { return player }
        for child in view.subviews { if let found = mediaView(child) { return found } }
        return nil
    }

    static func checkScroll() throws {
        let fields: [String:Any] = ["layout":"dp", "bars":[], "notes":[[0,4,1]], "lasers":[],
            "clock":[[0,0,120,2],[1,2,240,4],[2,6,240,0],[3,6,240,4]],
            "reference":120, "normal":Array(repeating:300,count:19)+[260]]
        let timeline = try JSONDecoder().decode(ChartTimeline.self,from:JSONSerialization.data(withJSONObject:fields))
        precondition(timeline.beat(at:0.5) == 1 && timeline.beat(at:1.5) == 4)
        precondition(timeline.beat(at:2.9) == 6 && timeline.seconds(atBeat:6) == 3 && timeline.seconds(atBeat:8) == 3.5)
        var t = ChartTuning(layout:"dp")
        precondition(t.columns("dp") == Array(0...15))
        t.left.reverse(); t.right.swapAt(1,2)
        precondition(t.columns("dp") == [0,7,6,5,4,3,2,1,8,10,9,11,12,13,14,15])
        t.side = .left; precondition(t.columns("dp").count == 8)
        t.side = .right; precondition(t.columns("dp").last == 15 && t.columns("sp").last == 0)
        precondition(t.readout(timeline,bpm:120) == 300 && t.readout(timeline,bpm:240) == 150)
        t[.top] = 200; t[.lift] = 50; t[.bottom] = 150
        precondition(t.visible == 0.6 && t.readout(timeline,bpm:120) == 300)
        t.mode = .normal; t.normalLevel = 20
        precondition(t.readout(timeline,bpm:120) == 156)
        t.mode = .classic; t.setSpeed(2,bpm:240)
        precondition(t.speed(timeline) == 2 && t.readout(timeline,bpm:120) == 435)
        t.setGreen(282,bpm:240)
        precondition(t.readout(timeline,bpm:240) == 282 && t.readout(timeline,bpm:120) == 564)
        t[.bottom] = 990; precondition(t.visible == 0.001)
        precondition(AudioRatePicker.rates == [0.5,0.75,1,1.25,2])
    }

    static func main() async throws {
        try checkScroll()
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
            window.setContentSize(NSSize(width:690,height:750))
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
            let trackItem = studio.player.currentItem
            guard let media = mediaView(host), media.speeds.map(\.rate) == AudioRatePicker.rates else {
                fatalError("Native speed list is out of sync")
            }
            guard studio.player.defaultRate == 1 else { fatalError("default rate \(studio.player.defaultRate)") }
            AudioRatePicker.apply(0.5,to:studio.player)
            guard studio.player.rate == 0 else { fatalError("played while paused") }
            studio.player.play()
            for speed in AudioRatePicker.rates {
                if speed == 1.25 { media.selectSpeed(media.speeds[3]) }
                else { AudioRatePicker.apply(speed,to:studio.player) }
                try await wait("audio rate \(speed)") { studio.player.rate == speed }
                let selectionTime = studio.player.currentTime().seconds
                try await wait("audio starts at \(speed)") { studio.player.currentTime().seconds > selectionTime+0.035 }
                let start = studio.player.currentTime().seconds, wall = ProcessInfo.processInfo.systemUptime
                try await Task.sleep(for:.milliseconds(320))
                let elapsed = ProcessInfo.processInfo.systemUptime-wall
                let moved = studio.player.currentTime().seconds - start
                let skew = abs((surface(host)?.position ?? 0)-studio.player.currentTime().seconds)
                FileHandle.standardError.write(Data("rate=\(speed) moved=\(moved) skew=\(skew) player=\(studio.player.rate) state=\(studio.player.timeControlStatus.rawValue)\n".utf8))
                guard abs(moved - elapsed*Double(speed)) < 0.10 else { fatalError("rate movement") }
                guard studio.player.currentItem === trackItem && skew < 0.16 else { fatalError("synchronization") }
            }
            AudioRatePicker.apply(1,to:studio.player)
            try await wait("advancing chart") { (surface(host)?.position ?? 0) > position + 0.4 }
            studio.player.pause()
            try await Task.sleep(for:.milliseconds(90))
            precondition(abs((surface(host)?.position ?? 0) - studio.player.currentTime().seconds) < 0.08)
            let item = studio.player.currentItem
            if !isVox && !studio.bgaPath.isEmpty {
                studio.useBGA = true
                try await wait("side by side chart") { studio.previewImage.frame != nil }
                try await capture("side")
                let start = studio.player.currentTime().seconds
                let picture = studio.previewImage.frame
                AudioRatePicker.apply(1.25,to:studio.player)
                studio.player.play()
                try await wait("BGA, chart and audio at 1.25x") {
                    studio.player.currentTime().seconds > start+0.55 && studio.previewImage.frame !== picture &&
                        abs((surface(host)?.position ?? 0)-studio.player.currentTime().seconds) < 0.10
                }
                studio.player.pause()
                precondition(studio.player.defaultRate == 1.25)
            }
            studio.showChart = false
            try await wait("hidden chart") { studio.chartData == nil && surface(host) == nil }
            precondition(studio.player.currentItem === item || studio.useBGA)
            var settings = ChartTuning(layout:chart.layout)
            if isVox {
                precondition(settings.readout(chart,bpm:chart.reference).rounded() == 6)
                settings.mode = .direct; settings.setSpeed(9,bpm:chart.reference)
                precondition(settings.speed(chart) == 8)
            }
            settings[.top] = 125; settings[.lift] = 50; settings[.bottom] = 70
            if !isVox {
                settings.side = .right; settings.right.reverse()
                studio.chartPreferences[chart] = settings
                studio.showChart = true
                try await wait("restored chart tuning") { surface(host)?.displayedLanes == [14,13,12,11,10,9,8,15] }
                precondition(studio.player.defaultRate == 1.25 || studio.bgaPath.isEmpty)
                try await capture("2p")
                settings.side = .both
            }
            host.rootView = AnyView(EmptyView()); studio.cancel()
            host.rootView = AnyView(ChartOptions(data:chart,live:ChartLive(chart.reference),tuning:.constant(settings))
                .environment(\.colorScheme,.dark).background(Color(nsColor:.darkGray)))
            try await capture("options-\(chart.layout)")
            host.rootView = AnyView(EmptyView())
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
        print("PASS: native IIDX SP/DP, SDVX lasers, BMS mixed audio, all five rates, SoF-lan, STOP, decks, covers, pause and seek")
    }
}

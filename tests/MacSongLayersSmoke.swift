import AppKit
import AVFoundation
import Combine

@main
struct MacSongLayersSmoke {
    @MainActor static func settled(_ studio: SongStudio) async throws {
        let until = Date().addingTimeInterval(120)
        while studio.busy {
            guard Date() < until else { fatalError("Timeout: \(studio.status)") }
            try await Task.sleep(for:.milliseconds(20))
        }
    }
    @MainActor static func waitForFrame(_ studio: SongStudio) async throws {
        let until = Date().addingTimeInterval(8)
        while studio.previewImage.frame == nil {
            guard Date() < until else { fatalError("Realtime frame: \(studio.status)") }
            try await Task.sleep(for:.milliseconds(20))
        }
    }
    @MainActor static func main() async throws {
        _ = NSApplication.shared
        let model = ViewerModel()
        defer { model.mediaControls.stop(); model.backend?.stop() }
        await model.startup()
        guard model.files.isEmpty, model.package == nil else { fatalError("Startup loaded files") }
        let fixture = URL(fileURLWithPath:ProcessInfo.processInfo.environment["IIDX_MEDIA_FIXTURES"]!)
        let bank = fixture.appendingPathComponent("34_S3PTest/data/sound/20032.s3p")
        await model.open(bank.path); await model.selectItem()
        guard model.package?.displayTitle.contains("Ascalon · Qrispy Joybox") == true,
              EngineInfo(family:"27+",library:nil).label == "27代+/SDVX6+" else { fatalError("Package song label or engine group") }
        guard model.canExportSong, model.hasSongPreview else { fatalError("S3P full-song command unavailable") }
        model.selectedItem = "song"; await model.selectItem()
        guard model.isSongPreview, model.previewKind == "song", model.asset == nil else { fatalError("Song preview row selected an audio track") }
        let studio = SongStudio(model:model)
        guard !studio.originalAudio else { fatalError("S3P song opened as one track") }
        studio.load(preview:true); try await settled(studio)
        guard studio.canPreview, studio.chart == 1 else { fatalError("S3P chart: \(studio.status)") }
        guard studio.player.currentItem != nil, studio.player.rate == 0, !studio.useBGA, !studio.useLayer else { fatalError("Main song preview did not start in paused audio mode") }
        studio.preview(); try await settled(studio)
        guard studio.status == "播放中", let audio = studio.player.currentItem?.asset else { fatalError("S3P audio: \(studio.status)") }
        guard try await audio.load(.duration).seconds >= 1.99 else { fatalError("Late keys were truncated") }
        studio.player.pause()
        studio.useBGA = true
        await studio.player.seek(to:CMTime(seconds:0.5,preferredTimescale:600))
        let item = studio.player.currentItem
        await studio.refreshVisuals()
        try await waitForFrame(studio)
        guard studio.player.rate == 0, abs(studio.player.currentTime().seconds - 0.5) < 0.1,
              studio.player.currentItem === item else { fatalError("BGA replaced the preview audio or reset its position") }
        studio.noteNumber = "1"
        studio.findKeysound()
        while studio.keysoundBusy { try await Task.sleep(for:.milliseconds(20)) }
        guard let key = studio.keysound, key.sample > 0, key.total > 0 else { fatalError("Keysound lookup: \(studio.status)") }
        studio.cancel()
        let boss=fixture.appendingPathComponent("27_BossTest/data/sound/26007.s3p")
        if FileManager.default.fileExists(atPath:boss.path) {
            await model.open(boss.path);await model.selectItem()
            let bossStudio=SongStudio(model:model);bossStudio.videoMode=true;bossStudio.load();try await settled(bossStudio)
            guard bossStudio.layerStates.map(\.id) == ["clear", "failed"], bossStudio.hasLayerGauge else {
                fatalError("Boss states or HP controls missing")
            }
            bossStudio.layerState="failed";bossStudio.layerGauge=50
            bossStudio.preview(autoplay:false);try await settled(bossStudio)
            await bossStudio.refreshVisuals()
            try await waitForFrame(bossStudio)
            let sameItem = bossStudio.player.currentItem
            let original = bossStudio.previewImage.frame
            bossStudio.setLiveGauge(20)
            for _ in 0..<100 {
                if bossStudio.previewImage.frame !== original { break }
                try await Task.sleep(for:.milliseconds(10))
            }
            guard bossStudio.previewImage.frame !== original, bossStudio.player.currentItem === sameItem,
                  bossStudio.player.rate == 0 else { fatalError("Gauge did not update the paused Layer in place") }
            bossStudio.cancel()
        }
        let voice = model.home.appendingPathComponent("voice.s3p")
        try FileManager.default.copyItem(at:bank,to:voice)
        await model.open(voice.path); await model.selectItem()
        guard !model.hasSongPreview else { fatalError("Voice bank has a full-song row") }
        let voiceStudio = SongStudio(model:model)
        guard voiceStudio.originalAudio else { fatalError("Voice bank requested a chart") }
        voiceStudio.load(); try await settled(voiceStudio)
        guard voiceStudio.canPreview else { fatalError("Voice preview: \(voiceStudio.status)") }
        voiceStudio.cancel()
        let game = URL(fileURLWithPath:ProcessInfo.processInfo.environment["IIDX_GAME_ROOT"]!)
        for song in ["03013","16020","26068","28053"] {
            await model.open(game.appendingPathComponent("33_Sparkle_Shower/data/sound/\(song).ifs").path)
            let songStudio = SongStudio(model:model); songStudio.videoMode = true
            songStudio.load(); try await settled(songStudio)
            guard songStudio.layerAnimation == -2,
                  songStudio.layerChoices.contains(where: { $0.id == -2 && $0.name == "跟随谱面" }) else { fatalError("Layer defaults: \(song), \(songStudio.status)") }
            if song == "03013" {
                songStudio.useBGA = false
                songStudio.preview(autoplay:false); try await settled(songStudio)
                await songStudio.refreshVisuals(); try await waitForFrame(songStudio)
                let oldFrame = songStudio.previewImage.frame
                guard songStudio.poorDuration > 0 else { fatalError("Missing POOR animation in THE SAFARI") }
                songStudio.previewPOOR()
                for _ in 0..<100 {
                    if songStudio.previewImage.frame !== oldFrame { break }
                    try await Task.sleep(for:.milliseconds(10))
                }
                guard songStudio.previewImage.frame !== oldFrame, songStudio.player.currentTime().seconds < 0.05,
                      songStudio.player.rate == 0 else { fatalError("POOR did not play independently of the song") }
                let firstPOOR = songStudio.previewImage.frame
                for _ in 0..<60 {
                    if songStudio.previewImage.frame !== firstPOOR { break }
                    try await Task.sleep(for:.milliseconds(10))
                }
                guard songStudio.previewImage.frame !== firstPOOR else { fatalError("POOR only showed one frame") }
            }
            songStudio.cancel()
        }
        let entelecheia = game.appendingPathComponent("33_Sparkle_Shower/data/sound/22065.ifs")
        if FileManager.default.fileExists(atPath:entelecheia.path) {
            model.renderMode = "cpu"
            await model.open(entelecheia.path); await model.selectItem()
            let live = SongStudio(model:model)
            live.load(); try await settled(live)
            live.preview(autoplay:false); try await settled(live)
            await live.player.seek(to:CMTime(seconds:4.3,preferredTimescale:600),toleranceBefore:.zero,toleranceAfter:.zero)
            await live.refreshVisuals(); try await waitForFrame(live)
            var frames = 0
            let observer = live.previewImage.$frame.dropFirst().sink { if $0 != nil { frames += 1 } }
            live.player.play()
            try await Task.sleep(for:.seconds(2))
            live.player.pause()
            observer.cancel()
            let position = live.player.currentTime().seconds
            guard frames >= 30, position >= 5.8 else {
                fatalError("entelecheia CPU playback stalled: \(frames) frames at \(position)s, \(live.status)")
            }
            print("entelecheia CPU playback: \(frames) frames in 2s")
            live.cancel()
        }
        await model.scan(fixture.appendingPathComponent("20_MediaTest/data").path)
        model.search="qrispy";await model.library.waitForResults()
        guard model.filteredFiles.count == 3 else { fatalError("Composer search did not find audio, Layer and BGA") }
        print("PASS: song search, realtime BGA and boss Layer, live gauge, one-shot POOR, chart keysounds")
    }
}

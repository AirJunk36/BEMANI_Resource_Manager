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

    static func checkTransitions(_ studio: SongStudio, _ stage: SDVXStagePlayer, _ live: ChartLive,
                                 capture: (String) async throws -> Void) async throws {
        let hud = stage.hud, clip = hud.transport, player = studio.player
        guard let atlas = hud.atlas, atlas.readySeconds > 0, atlas.endSeconds > 0 else { return }
        let original = live.tuning, originalPosition = player.currentTime()
        var value = original
        value.display.ready = true
        value.display.ending = true
        live.tuning = value
        await player.seek(to:.zero,toleranceBefore:.zero,toleranceAfter:.zero)
        player.play()
        try await wait("ready frame") { clip.active && clip.elapsed > 1.25 && hud.readyImage != nil }
        precondition(studio.clipTransport === clip && player.rate == 0)
        for ending in [false,true] {
            if ending {
                player.pause()
                let end = studio.chartData?.playEnd ?? 0
                let duration = player.currentItem?.duration.seconds ?? 0
                if end > 1 && end < duration-0.75 {
                    await player.seek(to:CMTime(seconds:end-0.8,preferredTimescale:44100),
                                      toleranceBefore:.zero,toleranceAfter:.zero)
                    player.play()
                    try await wait("award overlaps the tail") { clip.active && clip.ending }
                    let trigger = player.currentTime().seconds
                    precondition(trigger >= end-0.01 && trigger < end+0.2 && player.rate > 0)
                    print("PASS last event \(end), award \(trigger), audio \(duration)")
                } else {
                    await player.seek(to:originalPosition,toleranceBefore:.zero,toleranceAfter:.zero)
                    hud.end(player,display:value.display) {}
                }
                try await wait("ending frame") { clip.active && clip.elapsed > 0.35 && hud.readyImage != nil }
            }
            let control = studio.model.mediaControls
            control.perform(.pause)
            let frame = hud.readyImage, elapsed = clip.elapsed
            let sound = clip.sound
            precondition(clip.paused && ending == clip.ending && sound?.isPlaying != true)
            try await capture(ending ? "ending-pause" : "ready-pause")
            precondition(hud.readyImage === frame && clip.elapsed == elapsed && player.rate == 0)
            control.perform(.toggle)
            try await wait("transition resume") { !clip.paused && clip.elapsed > elapsed+0.12 && frame !== hud.readyImage }
            if let sound, sound.duration > clip.elapsed+0.05 {
                precondition(abs(sound.currentTime-clip.elapsed) < 0.25)
            }
            if ending, let result = hud.performance.run?.result, value.display.gauge.automatic,
               ["ultimate","perfect","perfect_s"].contains(result),
               let split = atlas.endDurations[result], let complete = atlas.endDurations["complete"] {
                precondition(abs(clip.duration - (split + 1.0/3 + complete)) < 0.01)
                let award = hud.readyImage
                try await wait("TRACK COMPLETE after award") {
                    clip.active && clip.elapsed > split + 0.6 && hud.readyImage !== award
                }
                print("PASS \(result) followed by TRACK COMPLETE, \(clip.duration)s")
            }
            if ending {
                hud.skipClip()
                player.pause()
                await player.seek(to:originalPosition,toleranceBefore:.zero,toleranceAfter:.zero)
            } else {
                try await wait("scrolling count-in") { clip.scrolling && hud.readyImage == nil }
                let lead = clip.introRemaining
                precondition(lead > 1 && player.rate == 0)
                control.perform(.pause)
                let parked = clip.introRemaining
                try await Task.sleep(for:.milliseconds(100))
                precondition(clip.introRemaining == parked && !clip.scrolling)
                control.perform(.toggle)
                try await wait("start song after count-in") { player.rate > 0 && player.currentTime().seconds > 0.1 }
            }
            precondition(!clip.active && clip.sound == nil)
        }
        live.tuning = original
        print("SDVX ready, ending and media controls passed")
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

    static func find<T: NSView>(_ view: NSView, _ type: T.Type, id: String) -> T? {
        if let match = view as? T, match.identifier?.rawValue == id { return match }
        for child in view.subviews {
            if let match = find(child,type,id:id) { return match }
        }
        return nil
    }

    static func checkIIDXWorkspace(_ window:NSWindow,_ host:NSView,_ studio:SongStudio,
                                   capture:(String) async throws -> Void) async throws {
        let defaults = UserDefaults.standard, key = "iidxSettingsCollapsed"
        let previous = defaults.object(forKey:key)
        let size = host.bounds.size
        defer {
            defaults.set(previous,forKey:key)
            window.setContentSize(size)
        }
        let item = studio.player.currentItem
        defaults.set(false,forKey:key)
        try await wait("IIDX inline settings") { find(host,ChartNumberInput.self,id:"chart.green") != nil }
        guard let canvas = surface(host), let player = mediaView(host) else { fatalError("Missing IIDX preview") }
        let expanded = canvas.bounds.height
        defaults.set(true,forKey:key)
        try await wait("IIDX fold") { canvas.bounds.height > expanded + 100 }
        defaults.set(false,forKey:key)
        try await wait("IIDX unfold") { abs(canvas.bounds.height - expanded) < 2 }
        for width in [CGFloat(390),1070] {
            window.setContentSize(NSSize(width:width,height:width == 390 ? 540 : 860))
            try await capture("iidx-workspace-\(Int(width))")
            let transport = player.convert(player.bounds,to:nil)
            let area = canvas.convert(canvas.bounds,to:nil)
            precondition(area.minY >= transport.maxY-1 && transport.height >= 46)
            precondition(canvas.bounds.height > 150 && transport.minY >= 120)
            precondition(surface(host) === canvas && mediaView(host) === player && studio.player.currentItem === item)
        }
        print("PASS IIDX upper preview, pinned playback and collapsible lower settings")
    }

    static func checkVF(_ host:NSView, _ live:ChartLive) async throws {
        let box = NSHostingView(rootView:ProfileNumberInput(value:live.binding.display.profile.vf))
        box.frame = NSRect(x:10,y:10,width:94,height:25)
        host.addSubview(box)
        let original = live.tuning, bpm = live.bpm
        defer { box.removeFromSuperview(); live.bpm = bpm; live.tuning = original }
        try await wait("VF field") { find(box,ChartNumberInput.self,id:"chart.vf") != nil }
        guard let window = host.window, let field = find(box,ChartNumberInput.self,id:"chart.vf"),
              window.makeFirstResponder(field), let editor = field.currentEditor() as? NSTextView else {
            fatalError("Cannot edit VF")
        }
        editor.selectAll(nil)
        editor.insertText("17.",replacementRange:editor.selectedRange())
        live.bpm += 17
        // Reconfigure the same field as SwiftUI does when the HUD updates.
        box.rootView = ProfileNumberInput(value:live.binding.display.profile.vf)
        try await Task.sleep(for:.milliseconds(90))
        precondition(editor.string == "17." && field.currentEditor() === editor && live.tuning == original)
        editor.insertText("021",replacementRange:editor.selectedRange())
        editor.insertNewline(nil)
        try await wait("VF commit on return") { live.tuning.display.profile.vf == 17.021 }
        func radar() -> ProfileNumberInput { ProfileNumberInput(value:live.binding.display.profile.radarValues[2],axis:2) }
        // The field identity normally changes when the GACHI panel appears.
        let group = NSHostingView(rootView:radar())
        group.frame = box.frame
        host.addSubview(group)
        defer { group.removeFromSuperview() }
        try await wait("radar field") { find(group,ChartNumberInput.self,id:"chart.radar.2") != nil }
        guard let input = find(group,ChartNumberInput.self,id:"chart.radar.2"),
              window.makeFirstResponder(input), let draft = input.currentEditor() as? NSTextView else {
            fatalError("Cannot edit radar")
        }
        draft.selectAll(nil)
        draft.insertText("148.",replacementRange:draft.selectedRange())
        for _ in 0..<4 {
            live.bpm += 1
            group.rootView = radar()
            try await Task.sleep(for:.milliseconds(30))
            precondition(input.currentEditor() === draft && draft.string == "148.")
        }
        draft.insertText("57",replacementRange:draft.selectedRange())
        window.makeFirstResponder(nil)
        try await wait("radar commit on blur") { live.tuning.display.profile.radarValues[2] == 148.57 }
        precondition(live.tuning.display.profile.vf == 17.021)
        var profile = live.tuning.display.profile
        profile.radarValues = [-1,0,100,200,249.99,293]
        precondition(profile.radarValues == [0,0,100,200,249.99,250])
        print("PASS VF and radar editing")
    }

    static func checkInput(_ host: NSView, _ live: ChartLive, _ chart: ChartTimeline) async throws {
        guard let window = host.window, let field = find(host,ChartNumberInput.self,id:"chart.green"),
              let slider = find(host,NSSlider.self,id:"chart.HI-SPEED") else { fatalError("Missing speed controls") }
        let original = live.tuning
        window.makeFirstResponder(field)
        guard let editor = field.currentEditor() as? NSTextView else { fatalError("Not editing") }
        editor.selectAll(nil)
        editor.insertText("2",replacementRange:editor.selectedRange())
        live.bpm = 172
        try await Task.sleep(for:.milliseconds(60))
        precondition(editor.string == "2" && live.tuning == original)
        editor.insertText("7",replacementRange:editor.selectedRange())
        live.bpm = 156
        try await Task.sleep(for:.milliseconds(60))
        precondition(editor.string == "27" && live.tuning == original)
        editor.insertText("9",replacementRange:editor.selectedRange())
        editor.insertNewline(nil)
        try await wait("commit green on return") { live.tuning.green == 279 && live.tuning.anchor == 156 }
        window.makeFirstResponder(field)
        guard let next = field.currentEditor() as? NSTextView else { fatalError("Not editing") }
        next.selectAll(nil)
        next.insertText("315",replacementRange:next.selectedRange())
        window.makeFirstResponder(nil)
        try await wait("commit green on blur") { live.tuning.green == 315 }
        for i in 0...20 {
            let speed = Double(i)/10 + 1
            slider.doubleValue = speed
            _ = slider.sendAction(slider.action,to:slider.target)
            precondition(abs(live.tuning.speed(chart)-speed) < 0.001)
        }
        try await Task.sleep(for:.milliseconds(60))
        precondition(field.stringValue == String(Int(live.tuning.readout(chart,bpm:live.bpm))))
        print("PASS green draft, BPM changes, Return, blur and continuous tuning")
    }

    static func checkScroll() throws {
        let fields: [String:Any] = ["layout":"dp", "bars":[], "notes":[[0,4,1]], "lasers":[],
            "clock":[[0,0,120,2],[1,2,240,4],[2,6,240,0],[3,6,240,4]],
            "reference":120, "normal":Array(repeating:300,count:19)+[260]]
        let timeline = try JSONDecoder().decode(ChartTimeline.self,from:JSONSerialization.data(withJSONObject:fields))
        precondition(timeline.beat(at:0.5) == 1 && timeline.beat(at:1.5) == 4)
        precondition(timeline.beat(at:2.9) == 6 && timeline.seconds(atBeat:6) == 3 && timeline.seconds(atBeat:8) == 3.5)
        for (t,expected) in [(1.049,"on"),(1.05,"lp"),(1.10,"on"),(1.075,"lp")] {
            precondition(ChartTimeline.heldLaser(at:t,missed:false) == expected)
            precondition(ChartTimeline.heldLaser(at:t,missed:true) == "miss")
        }
        // A full-width six-beat diagonal can cross both clipping planes.
        let sweep = [0.0,6,0,1,0]
        for scale in [SDVXTrackScale.length, SDVXTrackScale.position] {
            precondition(scale.percent(scale.base) == 100 && scale.stored(100) == scale.base)
            for n in [93.0,99.8,100.25,111.2] { precondition(scale.percent(scale.stored(n)) == n) }
            precondition(scale.percent(scale.stored(0)) == scale.range.lowerBound)
        }
        precondition(SDVXTrackScale.snapped(99) == 100 && SDVXTrackScale.snapped(100.8) == 100)
        precondition(SDVXTrackScale.snapped(102) == 102)
        precondition(abs(SDVXCameraView.visibleBeats*0.1-0.7083333333) < 1e-6)
        for far in [0.097928,0.17,1.0,1.9,3.0] {
            for h in [400.0,800.0,1200.0] {
                var previous = -Double.infinity
                for step in -25...10 {
                    let p = Double(step)/100
                    let row = ChartTimeline.approachRow(p,height:h,far:far)
                    let tip = ChartTimeline.laserTip(row:row,height:h,far:far,radius:90)
                    let base = row+2.45*tip.half
                    let front = base+ChartTimeline.laserTip(row:base,height:h,far:far,radius:90).length
                    precondition(front > previous && tip.half > 0)
                    if step == -25 { precondition(front < 0) }
                    if step == 0 { precondition(row == 0 && front > 0) }
                    previous = front
                }
            }
        }
        let farTip = ChartTimeline.laserTip(row:0,height:800,far:0.17,radius:60)
        precondition(abs(farTip.length - 800*0.017/0.917) < 1e-8)
        let enter = ChartTimeline.visibleLaser(sweep,from:-1,to:2.25)
        let middle = ChartTimeline.visibleLaser(sweep,from:1.5,to:4.5)
        let leave = ChartTimeline.visibleLaser(sweep,from:3,to:8)
        precondition(enter == (0,2.25,1,0.625) && middle == (1.5,4.5,0.75,0.25))
        precondition(leave == (3,6,0.5,0))
        precondition(ChartTimeline.visibleLaser([1,1,1,0,1],from:0,to:2) == (1,1,0,1))
        precondition(ChartTimeline.visibleLaser([0,8,0,-0.5,1.5],from:1,to:7) == (1,7,-0.25,1.25))
        precondition(ChartTimeline.visibleLaser([1,1,1,1.5,-0.5],from:0,to:2) == (1,1,1.5,-0.5))
        let down = ChartVisuals(lane:0.25), up = ChartVisuals(lane:-0.25)
        precondition(down.laneCut(far:1,travel:1,behind:0) == 0.25)
        precondition(up.laneCut(far:1,travel:1,behind:0) == 0.75)
        precondition(down.laneCut(far:0.17,travel:1,behind:0) < 0.06)
        precondition(down.laneCut(far:1,travel:0.5,behind:0) == 0)
        var motion = fields
        motion["layout"] = "sdvx"
        motion["spins"] = [[1.0,7,6,1],[9,4,7,-3],[14,1,7,-0.5]]
        motion["camera"] = [[0.0,2,2,0.17,1,1],[15,2,2,0.17,1,1],[17,362,2,0.17,1,1],[18,362,2,0.21,0.91,1.14,1],[19,452,2,1.01,0.5,3,0.65]]
        let roll = try JSONDecoder().decode(ChartTimeline.self,from:JSONSerialization.data(withJSONObject:motion))
        for (time,expected) in [(1.75,92.0),(2.5,182.0),(3.25,272.0),(10.5,-538.0),(16.0,182.0)] {
            let pose = roll.view(at:time,motion:true)
            precondition(abs(pose.angle*180 / .pi-expected)<0.01 && abs(pose.deck)<0.70)
            if time<15 { precondition(abs(pose.deck-2 * .pi/180)>0.02) }
            let still = roll.view(at:time,motion:false)
            precondition(still.angle==0 && still.deck==0 && still.width==1 && still.length==1)
        }
        let distant = roll.view(at:18,motion:true)
        precondition(abs(distant.width-0.91)<0.001 && abs(distant.length-1.14)<0.001 && abs(distant.far-0.21)<0.001)
        let vertical = roll.view(at:19,motion:true)
        precondition(vertical.travel == 0.65 && vertical.far > 1 && vertical.length == 3)
        precondition(abs(roll.view(at:18.5,motion:true).travel-0.825) < 0.0001)
        precondition(roll.view(at:18.5,motion:false).travel == 1 && distant.travel == 1)
        precondition(roll.view(at:1.5,motion:true).deck > 0.54)
        precondition(roll.view(at:4.5,motion:true).deck < -0.15)
        for time in [1.0,4.0,8.0,9.0,12.0,13.0] {
            let pose = roll.view(at:time,motion:true)
            precondition(abs((pose.angle*180 / .pi-2).remainder(dividingBy:360))<0.001)
            if time != 4 && time != 12 { precondition(abs(pose.deck*180 / .pi-2)<0.001) }
        }
        let miss = SDVXRun(frames:[],result:"crash",max_ex:0,misses:[[],[],[],[],[],[],[1,2]],timing:nil)
        let missed = roll.view(at:2.5,motion:true,run:miss)
        let swing = roll.view(at:14.21,motion:true)
        precondition(missed.angle==missed.deck && abs(missed.angle)<0.05)
        precondition(swing.angle < -1 && swing.deck < -0.39 && swing.deck > -0.47)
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

    static func checkResultClock() async throws {
        let clip = SDVXClipTransport(), player = AVPlayer()
        clip.begin(ending:true,tail:player)
        try await clip.start(nil,duration:2,player:player)
        try await Task.sleep(for:.milliseconds(40))
        precondition(clip.sceneTime(120,rate:2) == 120)
        clip.songFinished()
        try await Task.sleep(for:.milliseconds(60))
        clip.setPaused(true)
        let frozen = clip.sceneTime(120,rate:2)
        precondition(frozen > 120.08)
        try await Task.sleep(for:.milliseconds(50))
        precondition(clip.sceneTime(120,rate:2) == frozen)
        clip.setPaused(false)
        try await Task.sleep(for:.milliseconds(40))
        precondition(clip.sceneTime(120,rate:2) > frozen+0.04)
        clip.stop()
        precondition(clip.sceneTime(0,rate:1) == 0)
    }

    static func main() async throws {
        try checkScroll()
        try await checkResultClock()
        for mode in ["excessive", "maxxive"] {
            var gauge = SDVXGauge(mode:mode,ars:true,automatic:false,percent:1)
            gauge.update()
            precondition(gauge.mode == mode)
            gauge.percent = 0
            gauge.update()
            precondition(gauge.mode == (mode == "maxxive" ? "excessive" : "effective"))
            gauge.ars = false
            gauge.mode = mode
            gauge.update()
            precondition(gauge.mode == mode)
        }
        var settings = ChartTuning.Display()
        for (judgement, result) in [("near","ultimate"),("critical","perfect"),("scritical","perfect_s")] {
            settings.judgement = judgement
            precondition(settings.result == result)
        }
        settings.gauge = SDVXGauge(automatic:false,percent:69)
        precondition(settings.result == "crash")
        settings.gauge.percent = 70
        precondition(settings.result == "complete")
        settings.gauge.mode = "permissive"
        settings.gauge.percent = 1
        precondition(settings.result == "complete")
        settings.gauge.percent = 0
        precondition(settings.result == "crash")
        for (hp,text) in [(0.0,"0.00"),(0.05,"0.05"),(9.09,"9.09"),(9.999,"9.99"),
                          (10.0,"10.0"),(99.99,"99.9"),(100.0,"100")] {
            for version in [6,7] { precondition(SDVXGauge.percentage(hp,version:version) == text) }
        }
        precondition(SDVXGauge.percentage(9.99,version:5) == "9")
        let gauge = SDVXGauge()
        precondition(gauge.value(count:0,total:0) == 0)
        precondition(gauge.value(count:49,total:100) == 70)
        precondition(gauge.value(count:75,total:100) == 100)
        let notice = SDVXSkin.Notice(side:1,loop:20,out:70,fps:120,frames:(0..<80).map { String($0) })
        precondition(notice.sprite(remaining:1.2,leadMS:0) == nil)
        precondition(notice.sprite(remaining:140.0/120,leadMS:0) == "0")
        precondition(notice.sprite(remaining:0.001,leadMS:0) == "69")
        precondition(notice.sprite(remaining:0,leadMS:0) == "70")
        precondition(notice.sprite(remaining:-0.1,leadMS:0) == "76")
        precondition(notice.sprite(remaining:-0.2,leadMS:0) == nil)
        precondition(notice.sprite(remaining:0.4,leadMS:250) == nil)
        precondition(notice.sprite(remaining:0.2,leadMS:-1) == nil)
        precondition(notice.sprite(remaining:0.25,leadMS:1000) == "35")
        NSApplication.shared.setActivationPolicy(.accessory)
        let old = AppLanguage.shared.code
        let model = ViewerModel()
        defer { AppLanguage.shared.code = old; model.mediaControls.stop(); model.backend?.stop() }
        model.mediaControls.attach(model)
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

        let samples = [
            ("IIDX",env["IIDX_GAME_ROOT"]! + "/22_PENDUAL/data/sound/05021.ifs"),
            ("SDVX",env["SDVX_GAME_ROOT"]! + "/data/music/2330_kiskillilia_laur/2330_kiskillilia_laur.s3v")
        ]
        for (game,path) in samples where FileManager.default.fileExists(atPath:path) {
            await model.open(path)
            precondition(model.hasSongPreview)
            model.selectedItem = "songDetails"
            await model.selectItem()
            precondition(model.isSongDetails && model.animation == nil && model.asset == nil)
            let info = try await model.decodedRequest(SongDetails.self,"song_details")
            precondition(info.game == game && !info.title.isEmpty && !info.artist.isEmpty)
            let chart = info.charts.first { $0.id == info.default_chart }!
            precondition(chart.pages > 1 && chart.bars > chart.per_page && chart.max_ex > 0)
            for n in [0,chart.pages-1] {
                let reply = try await model.request("song_sheet",["chart":chart.id,"page":n])
                let url = URL(fileURLWithPath:reply["path"] as! String)
                let image = try NSBitmapImageRep(data:Data(contentsOf:url))
                precondition(image?.pixelsWide == 1344 && (image?.pixelsHigh ?? 0) > 1000)
            }
            host.rootView = AnyView(SongDetailsView(model:model).id(model.packageRevision).background(Color(nsColor:.windowBackgroundColor)))
            window.setContentSize(NSSize(width:630,height:855))
            try await Task.sleep(for:.milliseconds(480))
            try await capture("details-"+game.lowercased())
            window.setContentSize(NSSize(width:386,height:565))
            try await capture("narrow-"+game.lowercased())
            host.rootView = AnyView(EmptyView())
            print("PASS \(game) details, first and last chart pages")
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
            if !isVox, let data = studio.chartData, let catalog = data.iidx, let worker = data.skinCore {
                precondition(catalog.themes.first?.version == 20)
                let skin = try await catalog.load(IIDXStyle(),backend:worker)
                precondition(IIDXPlayfield.available(skin,ChartTuning(layout:"sp")))
                precondition(IIDXTarget(grade:"AAA+").score(1000) == 945)
                precondition(IIDXTarget(grade:"%", custom:850).caption(103) == "DJ 85%")
                precondition(IIDXTarget(grade:"%", custom:855).caption(103) == "DJ 85.5%")
                precondition(IIDXTarget(grade:"%", custom:855).score(103) == 89)
                precondition(!IIDXTarget(grade:"jiko").manual && IIDXTarget(grade:"alave").manual)
                precondition(IIDXTarget(grade:"custom",custom:935).caption(1000) == "DJ 93.5%")
                let dp = ChartTuning(layout:"dp")
                precondition(IIDXPlayfield.movieRects(skin,dp).count == 4)
                if catalog.themes.first?.graph == true {
                    var style = ChartTuning(layout:"dp")
                    style.iidxStyle.graph = true
                    let graph = try await catalog.load(style.iidxStyle,backend:worker)
                    let left = IIDXPlayfield.movieRects(graph,style)
                    style.iidxGraphInside = true
                    let right = IIDXPlayfield.movieRects(graph,style)
                    precondition(left.count == 2 && left.allSatisfy { $0[0] < 960 })
                    precondition(right.count == 2 && right.allSatisfy { $0[0] > 960 })
                }
                try await checkIIDXWorkspace(window,host,studio,capture:capture)
                guard let live = surface(host)?.live else { fatalError("missing IIDX controls") }
                live.tuning.iidxStyle.slot = "off"
                try await capture("iidx-plain")
                live.tuning.iidxStyle.slot = ""
                try await capture("iidx-cabinet")
                precondition(studio.player.currentItem === initialItem && studio.player.rate == 0)
            }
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
            if isVox, let assets = chart.stage, !assets.default_deck.isEmpty {
                guard let canvas = surface(host), let live = canvas.live, let stage = canvas.stage else {
                    fatalError("Missing portrait stage")
                }
                let before = studio.player.currentItem
                let saved = live.tuning
                defer { live.tuning = saved }
                var value = saved
                value.stage = StageSelection()
                live.tuning = value
                try await wait("SDVX version default") { stage.hasDeck && stage.deck != nil && (assets.background.isEmpty || stage.picture != nil) }
                precondition(canvas.bounds.width >= 160 && canvas.bounds.height > canvas.bounds.width && abs(canvas.portraitRect.width*16-canvas.portraitRect.height*9) < 0.01 && canvas.portraitRect.height <= canvas.bounds.height+0.01)
                if !assets.background.isEmpty { precondition(stage.hasArt) }
                try await checkVF(host,live)
                try await capture("stage")
                if let newest = assets.themes.first {
                    precondition(stage.displayedVersion == newest.id)
                    let original = stage.skin
                    for theme in assets.themes.dropFirst() + [newest] {
                        let began = CACurrentMediaTime()
                        value.stage.version = theme.id == newest.id ? 0 : theme.id
                        live.tuning = value
                        try await wait("game interface \(theme.id)") { stage.displayedVersion == theme.id }
                        print("SDVX \(theme.id) skin ready in \(Int((CACurrentMediaTime()-began)*1000))ms")
                        precondition(studio.player.currentItem === before && abs(canvas.position-position)<0.02)
                        if !assets.background.isEmpty { precondition(stage.picture != nil) }
                        if theme.has_controller { precondition(stage.deck != nil) }
                        try await capture("version-\(theme.id)")
                    }
                    if assets.themes.count <= 4 { precondition(stage.skin === original) }
                }
                if stage.displayedVersion == 7 {
                    let profile = stage.hud.profile
                    try await wait("version 7 player") { profile.images != nil && stage.hud.atlas != nil }
                    let original = profile.images
                    value.display.profile.visible = true
                    value.display.profile.cardStyle = "gachi"
                    value.display.profile.radarValues = [100,110,96,88,127,53]
                    value.display.track = 0
                    live.tuning = value
                    try await wait("GACHI card") { profile.images != nil && profile.images !== original }
                    try await capture("profile-gachi")
                    let infinity = stage.hud.atlas
                    value.display.track = 1
                    live.tuning = value
                    try await wait("1ST TRACK") { stage.hud.atlas != nil && stage.hud.atlas !== infinity }
                    try await capture("first-track")
                    precondition(studio.player.currentItem === before && abs(canvas.position-position)<0.02)
                }
                try await checkTransitions(studio,stage,live,capture:capture)
                value.stage.background = false
                value.stage.nemsys = false
                value.stage.live2D = false
                value.chartVisuals = false
                value.trackMotion = false
                live.tuning = value
                try await wait("scene off") { !stage.hasDeck && !stage.hasArt && stage.picture == nil }
                precondition(studio.player.currentItem === before && studio.player.rate == 0)
                window.setContentSize(NSSize(width:410,height:595))
                try await capture("narrow")
                precondition(surface(host) === canvas)
                precondition(canvas.bounds.width >= 160 && canvas.bounds.height > canvas.bounds.width && abs(canvas.portraitRect.width*16-canvas.portraitRect.height*9) < 0.01 && canvas.portraitRect.height <= canvas.bounds.height+0.01)
                window.setContentSize(NSSize(width:690,height:750))
                value.stage.nemsys = true
                value.stage.deck = assets.decks.last!
                live.tuning = value
                try await wait("manual controller only") { stage.hasDeck && stage.deck != nil && !stage.hasArt }
                precondition(abs(canvas.position-position)<0.02 && studio.player.currentItem === before)
                try await capture("deck")
                live.tuning = saved
                if saved.stage.nemsys { try await wait("stage restored") { stage.hasDeck && stage.deck != nil && (assets.background.isEmpty || stage.picture != nil) } }
            }
            try await capture(chart.layout)
            if isVox {
                let cues = SDVXRun(frames:[],result:"complete",max_ex:0,misses:nil,
                    timing:[[0,2,-499],[0.1,1,227],[0.15,0,0],[0.2,3,0]])
                precondition(cues.feedback(0.74,threshold:2,duration:0.75)?[2] == -499)
                precondition(cues.feedback(0.76,threshold:1,duration:0.75)?[2] == 227)
                precondition(cues.feedback(0.75,threshold:2,duration:0.75) == nil)
                let frozen = chart.view(at:position,motion:false)
                precondition(frozen.angle == 0 && frozen.far == 0.097928 && frozen.width == 1 && frozen.length == 1)
                precondition(chart.effects(at:position,enabled:false).split == 0)
            }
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
                studio.useLayer = !studio.layerPath.isEmpty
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
                #if LAYOUT_TEST
                guard let display = surface(host) else { fatalError("Missing chart") }
                let wallStart = CACurrentMediaTime(), frames = display.presentedFrames
                var pictures = 0, previous = studio.previewImage.frame
                let changes = studio.previewImage.$frame.sink { image in
                    if image !== previous { pictures += 1; previous = image }
                }
                try await Task.sleep(for:.seconds(3))
                changes.cancel()
                let seconds = CACurrentMediaTime()-wallStart
                let drawn = display.presentedFrames-frames
                print("Combined playback BGA + Layer=\(studio.useLayer) chart=\(Double(drawn)/seconds) fps visual=\(Double(pictures)/seconds) fps")
                precondition(drawn > 0 && pictures > 0 && abs(display.position-studio.player.currentTime().seconds) < 0.1)
                #endif
                studio.player.pause()
                precondition(studio.player.defaultRate == 1.25)
            }
            studio.showChart = false
            try await wait("hidden chart") { studio.chartData == nil && surface(host) == nil }
            precondition(studio.player.currentItem === item || studio.useBGA)
            if !isVox && !studio.bgaPath.isEmpty { precondition(studio.player.defaultRate == 1.25) }
            var settings = ChartTuning(layout:chart.layout)
            if isVox {
                precondition(settings.readout(chart,bpm:chart.reference).rounded() == 6)
                settings.mode = .direct; settings.setSpeed(9,bpm:chart.reference)
                precondition(settings.speed(chart) == 8)
            }
            settings[.top] = 125; settings[.lift] = 50; settings[.bottom] = 70
            if isVox { precondition(settings.visible == 1 && settings.lift == 0) }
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
            let live = ChartLive(chart.reference,tuning:settings)
            host.rootView = AnyView(ChartOptions(data:chart,live:live)
                .environment(\.colorScheme,.dark).background(Color(nsColor:.darkGray)))
            try await capture("options-\(chart.layout)")
            if !isVox { try await checkInput(host,live,chart) }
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
        if let data=session.timeline {
            let source = ChartMovieSource.bms(session,path.path)
            let tuning = ChartTuning(layout:data.layout)
            let (worker,args) = try await source.input(tuning.display)
            let target = folder.deletingLastPathComponent().appendingPathComponent(folder.lastPathComponent+".mp4")
            defer { try? FileManager.default.removeItem(at:target) }
            let position = session.player.currentTime().seconds
            var fraction = 0.0
            try await ChartMovie.render(data,tuning:tuning,backend:worker,options:args,target:target,size:480,fps:60,rate:2) {
                precondition($0 >= fraction && $0 <= 1)
                fraction = $0
            }
            let movie = AVURLAsset(url:target)
            let tracks = try await movie.loadTracks(withMediaType:.video)
            let sound = try await movie.loadTracks(withMediaType:.audio)
            precondition(tracks.count == 1 && sound.count == 1 && fraction == 1)
            let size = try await tracks[0].load(.naturalSize)
            let length = try await movie.load(.duration).seconds
            precondition(size == CGSize(width:854,height:480) && length > 1 && length < 3)
            precondition(abs(session.player.currentTime().seconds-position)<0.01)
            print("PASS BMS chart movie \(size), \(length)s with audio")
        }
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

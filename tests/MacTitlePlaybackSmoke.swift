import AppKit
import Combine
import SwiftUI

// A native, wall-clock sample includes shared memory, JSON and SwiftUI updates.
// Report pacing instead of asserting a frame rate on different GPUs.
@main
struct MacTitlePlaybackSmoke {
    @MainActor static func timeline(_ view: NSView) -> NSSlider? {
        if let slider = view as? NSSlider, slider.identifier?.rawValue == "playback.timeline",
           slider.window != nil && !slider.isHiddenOrHasHiddenAncestor { return slider }
        for child in view.subviews {
            if let slider = timeline(child) { return slider }
        }
        return nil
    }
    @MainActor static func main() async throws {
        NSApplication.shared.setActivationPolicy(.accessory)
        let model = ViewerModel()
        defer { model.mediaControls.stop(); model.backend?.stop() }
        await model.startup()
        let env = ProcessInfo.processInfo.environment
        let root = URL(fileURLWithPath:env["IIDX_GAME_ROOT"]!)
        let paths = ["33_Sparkle_Shower/data/graphic/0/title.ifs",
                     "33_Sparkle_Shower/data/graphic/1/title.ifs",
                     "31_EPOLIS/contents/data/graphic/0/title.ifs"]
        let duration = Double(env["IIDX_PLAYBACK_DURATION"] ?? "") ?? 7.0
        let host = NSHostingView(rootView:ViewerWindow(model:model,startAutomatically:false))
        let window = NSWindow(contentRect:NSRect(x:0,y:0,width:1360,height:820),styleMask:[.titled,.resizable],backing:.buffered,defer:false)
        window.isReleasedWhenClosed=false;window.contentView=host;window.orderBack(nil)
        defer { window.close() }
        for file in paths {
            let path = root.appendingPathComponent(file)
            if !FileManager.default.fileExists(atPath:path.path) { continue }
            await model.open(path.path)
            for _ in 0..<500 {
                if !model.renderBusy && model.image != nil { break }
                try await Task.sleep(for:.milliseconds(20))
            }
            guard model.animation != nil, model.image != nil else { fatalError("Title: \(model.status)") }
            model.loop = true
            let seconds = duration > 0 ? duration : Double(model.animation!.length) / model.playbackFPS + 0.75
            let started=ProcessInfo.processInfo.systemUptime
            var stamps = [started]
            var stalls: [Int] = []
            let watch=model.preview.$image.dropFirst().sink { _ in
                let now = ProcessInfo.processInfo.systemUptime
                if now - stamps.last! > 0.05 { stalls.append(Int(model.frame)) }
                stamps.append(now)
            }
            model.togglePlay()
            try await Task.sleep(for:.seconds(seconds))
            model.pause(); watch.cancel()
            let elapsed=ProcessInfo.processInfo.systemUptime-started
            let intervals=zip(stamps,stamps.dropFirst()).map { ($1-$0)*1000 }.sorted()
            guard intervals.count>10, model.frame>0, model.backend?.process.isRunning==true else {
                fatalError("Stalled title: \(model.status)")
            }
            print("PACE \(file) \(model.renderMode) fps=\(String(format:"%.1f",Double(intervals.count)/elapsed)) " +
                  "p95=\(Int(intervals[intervals.count*95/100]))ms p99=\(Int(intervals[intervals.count*99/100]))ms " +
                  "worst=\(Int(intervals.last!))ms over50ms=\(intervals.filter { $0>50 }.count)")
            if !stalls.isEmpty { print("Long intervals after frames", stalls.prefix(16)) }
            guard let slider = timeline(host), slider.isEnabled, slider.maxValue == Double(model.animation!.length - 1) else {
                fatalError("Missing title playhead")
            }
            precondition(slider.doubleValue == model.timelineFrame)
            for value in [12.0, 35.0, 3.2] {
                slider.doubleValue = value
                precondition(slider.sendAction(slider.action, to: slider.target))
            }
            for _ in 0..<200 {
                if !model.renderBusy && model.frame == 3 { break }
                try await Task.sleep(for:.milliseconds(15))
            }
            precondition(model.frame == 3 && !model.isPlaying && model.timelineFrame == 3)
        }
    }
}

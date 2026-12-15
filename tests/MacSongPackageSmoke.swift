import AppKit
import AVKit
import SwiftUI

// Mount the empty sidebar before any file has been opened. A pre-populated
// model would hide missed updates when the user clicks a file in the library.
@main @MainActor
struct MacSongPackageSmoke {
    static func packageTable(_ view: NSView) -> NSTableView? {
        if let table = view as? NSTableView, table.accessibilityIdentifier() == "package.contents" {
            return table
        }
        for child in view.subviews {
            if let result = packageTable(child) { return result }
        }
        return nil
    }

    static func player(in view: NSView) -> AVPlayer? {
        if let media = view as? AVPlayerView { return media.player }
        for child in view.subviews { if let result = player(in: child) { return result } }
        return nil
    }

    static func main() async throws {
        NSApplication.shared.setActivationPolicy(.accessory)
        let env = ProcessInfo.processInfo.environment
        let root = URL(fileURLWithPath: env["IIDX_GAME_ROOT"]!)
        let model = ViewerModel()
        let old = AppLanguage.shared.code
        AppLanguage.shared.code = "zh-Hans"
        defer { model.mediaControls.stop(); model.backend?.stop(); AppLanguage.shared.code = old }
        let view = ViewerWindow(model: model, startAutomatically: false)
        let host = NSHostingView(rootView: view.background(Color(nsColor:.windowBackgroundColor)))
        let window = NSWindow(contentRect: NSRect(x: 0, y: 0, width: 1120, height: 720),
                              styleMask: [.titled, .resizable], backing: .buffered, defer: false)
        window.isReleasedWhenClosed = false
        window.contentView = host
        window.orderBack(nil)
        defer { window.close() }
        func wait(_ step: String, _ condition: () -> Bool) async throws {
            for _ in 0..<500 {
                host.layoutSubtreeIfNeeded()
                window.displayIfNeeded()
                if condition() { return }
                try await Task.sleep(for:.milliseconds(25))
            }
            fatalError("\(step): \(model.selectedItem ?? "-"), \(model.status), \(model.previewKind)")
        }
        func capture(_ file: String) throws {
            guard let dir = env["IIDX_LOCALIZATION_OUTPUT"],
                  let bitmap = host.bitmapImageRepForCachingDisplay(in:host.bounds) else { return }
            host.cacheDisplay(in:host.bounds, to:bitmap)
            try bitmap.representation(using:.png, properties:[:])!.write(to:URL(fileURLWithPath:dir).appendingPathComponent(file))
        }
        try await wait("Empty sidebar") { packageTable(host)?.numberOfRows == 0 }
        let folders = ["22_PENDUAL", "26_ROOTAGE", "31_EPOLIS/contents", "33_Sparkle_Shower"]
        for folder in folders {
            let path = root.appendingPathComponent(folder + "/data/sound/05021.ifs").path
            if !FileManager.default.fileExists(atPath:path) { continue }
            model.selectedFile = path
            try await wait("Library selection") { model.package?.path == path && !model.working && model.previewKind != "empty" }
            try await Task.sleep(for:.milliseconds(300))
            guard let table = packageTable(host), table.numberOfRows == 7, table.selectedRow == 1,
                  model.isSongPreview, model.previewKind == "song", model.hasSongPreview else {
                try capture("song-ifs-failure.png")
                fatalError("Missing song: \(model.selectedItem ?? "-") \(model.previewKind), rows \(packageTable(host)?.numberOfRows ?? -1)")
            }
            if folder == folders.first {
                try await wait("Full audio ready") { player(in:host)?.currentItem?.status == .readyToPlay }
                let song = player(in:host)!, original = song.currentItem
                song.isMuted = true
                AudioRatePicker.apply(0.75,to:song)
                song.play()
                try await wait("Playing song IFS") { song.currentTime().seconds > 0.25 }
                try capture("song-ifs.png")
                model.assetSearch = "_pre"
                try await wait("Filter within package") { table.numberOfRows == 2 && table.selectedRow == -1 }
                model.assetSearch = ""
                try await wait("Restore preview row") { table.numberOfRows == 7 && table.selectedRow == 1 }
                guard player(in:host) === song, song.currentItem === original, song.rate == 0.75 else {
                    fatalError("Package filter restarted playback or lost the selected rate")
                }
                song.pause()
                print("PASS playing 05021.ifs at 0.75x during package search")
                table.selectRowIndexes(IndexSet(integer:3), byExtendingSelection:false)
                try await wait("Expand bank") { table.numberOfRows > 10 && model.previewKind == "audio" && !model.working }
                table.selectRowIndexes(IndexSet(integer:1), byExtendingSelection:false)
                try await wait("Return to song") { model.previewKind == "song" }
                model.assetSearch = "no matches"
                try await wait("Empty filter") { table.numberOfRows == 0 }
            }
            print("PASS song IFS \(folder)")
        }
    }
}

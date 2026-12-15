import AppKit
import Combine
import ImageIO

struct SDVXStageCatalog: Decodable {
    let audio, chart, background, default_deck, title: String
    struct Event: Decodable { let time: Double; let name: String }
    let actors, backgrounds, models, decks: [String]
    struct Theme: Decodable {
        let id: Int
        let key: String
        let has_controller, lane_only: Bool
    }
    let deck_dir: String
    let themes: [Theme]
    func theme(_ version: Int) -> Theme? { themes.first { $0.id == version } ?? themes.first }
    let deck_events: [Event]
}

struct StageSelection: Equatable {
    var background = true, live2D = true, nemsys = true
    var scene = "", actor = "", deck = ""
    var version = 0

    mutating func validate(_ catalog: SDVXStageCatalog?) {
        if catalog?.theme(version)?.id != version { version = 0 }
        if catalog?.backgrounds.contains(scene) != true { scene = "" }
        if catalog?.models.contains(actor) != true { actor = "" }
        if catalog?.decks.contains(deck) != true { deck = "" }
    }

    func resolve(_ catalog: SDVXStageCatalog) -> StageSelection {
        var current = self
        current.validate(catalog)
        if current.scene.isEmpty { current.scene = catalog.background }
        if current.actor.isEmpty && !catalog.actors.isEmpty { current.actor = "auto" }
        if current.deck.isEmpty { current.deck = catalog.default_deck }
        if !background { current.scene = "" }
        if !live2D { current.actor = "" }
        if !nemsys { current.deck = "" }
        return current
    }
}

/// The atlas in the song worker's private cache holds uncompressed, premultiplied
/// sprites. Decode once per installation, never during the first note or slam.
final class SDVXSkin: @unchecked Sendable {
    struct Notice: Decodable {
        let side, loop, out: Int
        let fps: Double
        let frames: [String]
        var tail: Double { Double(frames.count-out)/fps }
        func sprite(remaining: Double, leadMS: Int) -> String? {
            guard leadMS >= 0, fps > 0, out > loop, out <= frames.count else { return nil }
            let authored = Double(out)/fps
            let lead = leadMS == 0 ? authored : Double(leadMS)/1000
            guard remaining <= lead, remaining > -tail else { return nil }
            var i: Int
            if remaining <= 0 { i = out+Int(-remaining*fps) }
            else {
                let elapsed = lead-remaining
                i = Int(elapsed*fps*max(1,authored/lead))
                if i >= out { i = loop+(i-loop)%(out-loop) }
            }
            return frames.indices.contains(i) ? frames[i] : nil
        }
    }
    struct Atlas: Decodable {
        let key, path: String
        let sprites: [String:[Int]]
        let avatars, ranks: [SDVXProfile.Choice]?
        let notices: [Notice]?
        let warnings: [String]?
        let layout: [String:[Double]]?
        let ready_seconds, end_seconds: Double?
        let end_durations: [String:Double]?
        let deck_boxes: [String:[Double]]?
        let deck_styles: [String:String]?
    }
    let notices: [Notice]
    let layout: [String:[Double]]
    let readySeconds, endSeconds: Double
    let endDurations: [String:Double]
    let deckBoxes: [String:[Double]]
    let deckStyles: [String:String]
    private var images: [String:CGImage] = [:]
    subscript(key: String) -> CGImage? { images[key] }
    init(_ atlas: Atlas) throws {
        notices = atlas.notices ?? []
        layout = atlas.layout ?? [:]
        readySeconds = atlas.ready_seconds ?? 0
        endSeconds = atlas.end_seconds ?? 0
        endDurations = atlas.end_durations ?? [:]
        deckBoxes = atlas.deck_boxes ?? [:]
        deckStyles = atlas.deck_styles ?? [:]
        let bytes = try Data(contentsOf:URL(fileURLWithPath:atlas.path),options:.mappedIfSafe)
        let rgb = CGColorSpaceCreateDeviceRGB()
        var cached = [Int:CGImage]()
        for (name,dims) in atlas.sprites where dims.count == 3 {
            let offset = dims[0], w = dims[1], h = dims[2]
            if let existing = cached[offset] { images[name] = existing; continue }
            guard w > 0, w <= 4096, h > 0, h <= 4096, offset >= 0, offset <= bytes.count-w*h*4,
                  let provider = CGDataProvider(data:bytes.subdata(in:offset..<(offset+w*h*4)) as CFData),
                  let image = CGImage(width:w,height:h,bitsPerComponent:8,bitsPerPixel:32,bytesPerRow:w*4,
                    space:rgb,bitmapInfo:CGBitmapInfo(rawValue:CGImageAlphaInfo.premultipliedFirst.rawValue).union(.byteOrder32Little),
                    provider:provider,decode:nil,shouldInterpolate:true,intent:.defaultIntent) else { continue }
            images[name] = image
            cached[offset] = image
        }
    }
    nonisolated static func controller(_ url: URL) -> CGImage? {
        guard let source = CGImageSourceCreateWithURL(url as CFURL,nil) else { return nil }
        return CGImageSourceCreateThumbnailAtIndex(source,0,[
            kCGImageSourceCreateThumbnailFromImageAlways:true,
            kCGImageSourceThumbnailMaxPixelSize:1350,
            kCGImageSourceShouldCacheImmediately:true] as CFDictionary)
    }
}

// The media clock owns time. A slow scene can drop frames, but it never
// queues work ahead of a seek and never delays drawing notes or controls.
@MainActor
final class SDVXStagePlayer: ObservableObject {
    @Published private(set) var loading = false
    @Published private(set) var warning = ""
    @Published private(set) var gauges: [String] = []

    func updateGauges(_ hud: SDVXSkin?) {
        let names = SDVXGauge.types.filter { hud?["gauge_"+$0] != nil }
        if gauges != names { gauges = names }
    }
    private static let skinCache: NSCache<NSString,SDVXSkin> = {
        let cache = NSCache<NSString,SDVXSkin>(); cache.countLimit = 4; return cache
    }()
    private static let deckCache: NSCache<NSURL,CGImage> = {
        let cache = NSCache<NSURL,CGImage>(); cache.countLimit = 6; return cache
    }()
    let hud = SDVXHUD()
    private var worker: Backend?
    private var task, skinTask, deckTask: Task<Void,Never>?
    private var catalog: SDVXStageCatalog?
    private var selection: StageSelection?
    private var lastTick = -1
    private var wanted = 0.0, actorScale = 1.0
    private var effects = true, isStill = false
    private var reader = RawFrameReader()
    private weak var surface: ChartCanvas?
    private(set) var picture: NSImage?
    private(set) var skin: SDVXSkin?
    private(set) var deck: CGImage?
    private(set) var deckName: String?
    var authoredDeck: Bool { deckName == "@version" && deck?.width == 1800 }
    private(set) var hasDeck = false, hasArt = false

    private(set) var displayedVersion = 0
    private var theme: SDVXStageCatalog.Theme?

    private func loadSkin(_ data: SDVXStageCatalog, selection: StageSelection, worker: Backend?) {
        let selected = data.theme(selection.version)
        guard theme?.key != selected?.key else { return }
        skinTask?.cancel(); skinTask = nil
        theme = selected
        guard let selected, let worker else {
            install(nil)
            return
        }
        if let cached = Self.skinCache.object(forKey:selected.key as NSString) {
            install(cached)
            return
        }
        skinTask = Task { [weak self] in
            do {
                // Coalesce keyboard changes before sending any disk work.
                if self?.skin != nil { try await Task.sleep(for:.milliseconds(36)) }
                try Task.checkCancellation()
                let atlas = try await worker.decoded(SDVXSkin.Atlas.self,"sdvx_skin",
                    ["audio":data.audio,"version":selected.id])
                try Task.checkCancellation()
                let textures = try await Task.detached(priority:.userInitiated) { try SDVXSkin(atlas) }.value
                guard let self, !Task.isCancelled else { return }
                Self.skinCache.setObject(textures,forKey:atlas.key as NSString)
                self.install(textures)
                if let warnings = atlas.warnings, !warnings.isEmpty { self.warning = warnings.map { tr($0) }.joined(separator:"\n") }
            } catch {
                if !Task.isCancelled {
                    self?.install(nil)
                    self?.warning = tr(error.localizedDescription)
                }
            }
        }
    }

    private func install(_ value: SDVXSkin?) {
        skin = value
        displayedVersion = value == nil ? 0 : theme?.id ?? 0
        skinTask = nil
        if deckName == "@version" { deckName = nil }
        updateDeck()
        surface?.needsDisplay = true
    }

    private func updateDeck() {
        guard let data = catalog, let choice = selection else { return }
        let automatic = choice.deck.isEmpty
        var name = automatic ? data.default_deck : choice.deck
        let override = automatic && effects ? data.deck_events.last(where:{ $0.time <= wanted })?.name : nil
        if let override { name = override }
        let standard = automatic && override == nil && theme?.has_controller == true &&
            (name.isEmpty || name == "nemsys_0000")
        if !choice.nemsys { name = "" }
        else if standard && (skinTask != nil || skin?["controller"] != nil) { name = "@version" }
        guard deckName != name else { return }
        deckName = name
        deckTask?.cancel()
        hasDeck = !name.isEmpty
        surface?.needsDisplay = true
        if name == "@version" {
            deck = skin?["controller"]
            return
        }
        guard !name.isEmpty, data.decks.contains(name) else { deck = nil; return }
        let url = URL(fileURLWithPath:data.deck_dir).appendingPathComponent(name+".png")
        if let cached = Self.deckCache.object(forKey:url as NSURL) { deck = cached; return }
        deckTask = Task { [weak self] in
            let image = await Task.detached(priority:.userInitiated) { SDVXSkin.controller(url) }.value
            guard let self, !Task.isCancelled else { return }
            if let image { Self.deckCache.setObject(image,forKey:url as NSURL) }
            deck = image
            hasDeck = image != nil
            surface?.needsDisplay = true
        }
    }

    func configure(_ surface: ChartCanvas, data: ChartTimeline, tuning: ChartTuning) {
        guard let catalog = data.stage, let home = data.home else { return }
        let changed = self.catalog?.chart != catalog.chart
        if changed { stop() }
        self.surface = surface
        self.catalog = catalog
        hud.configure(surface, data:data, tuning:tuning)
        guard changed || selection != tuning.stage else {
            update(surface.position,visuals:tuning.chartVisuals,scale:tuning.actorSize/100)
            return
        }
        let old = selection?.resolve(catalog)
        selection = tuning.stage
        loadSkin(catalog,selection:tuning.stage,worker:data.skinCore)
        let assets = tuning.stage.resolve(catalog)
        effects = tuning.chartVisuals
        actorScale = tuning.actorSize/100
        wanted = surface.position
        updateDeck()
        // A controller change never restarts a background or a Live2D model.
        if !changed && old?.scene == assets.scene && old?.actor == assets.actor { return }
        stopArt()
        let active = !assets.scene.isEmpty || !assets.actor.isEmpty
        task = Task { [weak self] in
            guard let self, !Task.isCancelled else { return }
            loading = active
            warning = ""
            guard active else { task = nil; return }
            do {
                try await Task.sleep(for:.milliseconds(50))
                let backend = try Backend(home:home,background:true)
                worker = backend
                let info = try await backend.request("sdvx_stage_open",[
                    "audio":catalog.audio,"chart":catalog.chart,"width":432,
                    "background":assets.scene,"model":assets.actor,
                    "visuals":effects,"renderer":"gpu"])
                guard !Task.isCancelled, worker === backend else { return }
                isStill = info["still"] as? Bool ?? false
                hasArt = info["background"] as? Bool == true || (info["models"] as? Int ?? 0) > 0
                if let messages = info["warnings"] as? [String], !messages.isEmpty {
                    warning = messages.map { tr($0) }.joined(separator:"\n")
                }
                try await render(backend)
            } catch { failed(error) }
        }
    }

    func update(_ seconds: Double, visuals: Bool, scale: Double) {
        wanted = seconds
        if actorScale != scale { actorScale = scale; lastTick = -1 }
        if effects != visuals { effects = visuals; lastTick = -1; updateDeck() }
        else if catalog?.deck_events.isEmpty == false { updateDeck() }
        guard task == nil, let backend = worker, !isStill, lastTick != Int(seconds*60) else { return }
        task = Task { [weak self] in
            guard let self, !Task.isCancelled else { return }
            do { try await render(backend) } catch { failed(error) }
        }
    }

    private func render(_ backend: Backend) async throws {
        repeat {
            let time = wanted, visuals = effects, scale = actorScale
            lastTick = Int(time*60)
            let reply = try await backend.request("sdvx_stage_frame",["seconds":time,"visuals":visuals,"actor_scale":scale])
            guard !Task.isCancelled, worker === backend else { return }
            if !isStill && (scale != actorScale || visuals != effects || abs(time-wanted) > 0.25) { continue }
            if reply["kind"] as? String == "raw" {
                picture = try reader.image(decode(PreviewInfo.self,reply))
                if loading || surface?.isAdvancing != true { surface?.needsDisplay = true }
            }
            if loading { loading = false }
        } while !isStill && lastTick != Int(wanted*60)
        task = nil
    }

    func reportHUD(_ error: Error) {
        warning = tr(error.localizedDescription)
    }

    private func failed(_ error: Error) {
        guard !Task.isCancelled else { return }
        loading = false
        warning = tr("场景加载失败") + "\n" + tr(error.localizedDescription)
        stopArt()
    }

    private func stopArt() {
        task?.cancel()
        task = nil
        worker?.stop(wait:false)
        worker = nil
        reader = RawFrameReader()
        picture = nil
        hasArt = false
        isStill = false
        lastTick = -1
        surface?.needsDisplay = true
    }

    func stop() {
        hud.stop()
        stopArt()
        skinTask?.cancel(); skinTask = nil
        deckTask?.cancel(); deckTask = nil
        deck = nil; deckName = nil; skin = nil; theme = nil; displayedVersion = 0
        hasDeck = false
        catalog = nil; selection = nil; surface = nil
    }
}

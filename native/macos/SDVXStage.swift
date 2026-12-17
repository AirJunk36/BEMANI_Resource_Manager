import AppKit
import Combine
import ImageIO

struct SDVXStageCatalog: Decodable {
    let audio, chart, background, default_deck, title: String
    let difficulty: Int?
    struct Event: Decodable { let time: Double; let name: String }
    let actors, backgrounds, models, decks: [String]
    struct Theme: Decodable {
        let id: Int
        let key: String
        let turn_key: String?
        let has_controller, lane_only: Bool
    }
    let deck_dir: String
    let deck_titles: [String:String]?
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
        // Give the entrance and exit two display ticks per source frame.
        // In Auto, fit two full loop passes before the pointer arrives.
        var lead: Double { 2*Double(out)/fps }
        var tail: Double { 2*Double(frames.count-out)/fps }
        func sprite(remaining: Double, leadMS: Int) -> String? {
            guard leadMS >= 0, fps > 0, out > loop, out <= frames.count else { return nil }
            let lead = leadMS == 0 ? self.lead : Double(leadMS)/1000
            guard remaining <= lead, remaining > -tail else { return nil }
            var i: Int
            if remaining <= 0 { i = out+Int(-remaining*fps/2) }
            else {
                let elapsed = lead-remaining
                let cycles = leadMS == 0 ? 2 : max(1,Int(((lead*fps-Double(2*loop))/Double(out-loop)).rounded()))
                let ticks = Double(2*loop+(out-loop)*cycles)
                let tick = min(Int(ticks)-1,Int(elapsed/lead*ticks))
                i = tick < 2*loop ? tick/2 : loop+(tick-2*loop)%(out-loop)
            }
            return frames.indices.contains(i) ? frames[i] : nil
        }
    }
    struct Atlas: Decodable {
        let key, path: String
        let sprites: [String:[Int]]
        let avatars, ranks, crews, titles: [SDVXProfile.Choice]?
        let crew: Int?
        let chart_radar: [Double]?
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
    // Cache only the active colour on each side. The original white type,
    // black trim, alpha and the intensity of the painted glow stay intact.
    @MainActor private var noticeTint = [-1,-1]
    @MainActor private var noticeImages = [[String:CGImage](),[String:CGImage]()]
    @MainActor func notice(_ key: String, side: Int, color: ChartLaserColor) -> CGImage? {
        guard (0..<2).contains(side), let source = images[key] else { return nil }
        let tone = color.rawValue
        if tone == side { return source }
        if let plate = images["\(key)_\(tone)"] { return plate }
        if noticeTint[side] != tone {
            noticeTint[side] = tone
            noticeImages[side].removeAll(keepingCapacity:true)
        }
        if let cached = noticeImages[side][key] { return cached }
        guard let src = source.dataProvider?.data, let bytes = CFDataCreateMutableCopy(nil,0,src),
              let p = CFDataGetMutableBytePtr(bytes) else { return source }
        let rgb = ChartLaserColor.rgb[tone]
        let b = rgb & 255, g = rgb >> 8 & 255, r = rgb >> 16 & 255
        for i in stride(from:0,to:CFDataGetLength(bytes),by:4) {
            let low = Int(min(p[i],p[i+1],p[i+2]))
            let range = Int(max(p[i],p[i+1],p[i+2]))-low
            if range < 4 { continue }
            p[i] = UInt8(low+(range*b+127)/255)
            p[i+1] = UInt8(low+(range*g+127)/255)
            p[i+2] = UInt8(low+(range*r+127)/255)
        }
        guard let provider = CGDataProvider(data:bytes),
              let image = CGImage(width:source.width,height:source.height,bitsPerComponent:8,bitsPerPixel:32,
                  bytesPerRow:source.bytesPerRow,space:source.colorSpace ?? CGColorSpaceCreateDeviceRGB(),
                  bitmapInfo:source.bitmapInfo,provider:provider,decode:nil,shouldInterpolate:true,intent:.defaultIntent)
        else { return source }
        noticeImages[side][key] = image
        return image
    }

    init(_ atlas: Atlas) throws {
        notices = atlas.notices ?? []
        layout = atlas.layout ?? [:]
        readySeconds = atlas.ready_seconds ?? 0
        endSeconds = atlas.end_seconds ?? 0
        endDurations = atlas.end_durations ?? [:]
        deckBoxes = atlas.deck_boxes ?? [:]
        deckStyles = atlas.deck_styles ?? [:]
        let bytes = try Data(contentsOf:URL(fileURLWithPath:atlas.path),options:.mappedIfSafe)
        let rgb = CGColorSpace(name:CGColorSpace.sRGB) ?? CGColorSpaceCreateDeviceRGB()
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
        let cache = NSCache<NSString,SDVXSkin>(); cache.countLimit = 5; return cache
    }()
    private static let deckCache: NSCache<NSURL,CGImage> = {
        let cache = NSCache<NSURL,CGImage>(); cache.countLimit = 6; return cache
    }()
    let hud = SDVXHUD()
    private var worker: Backend?
    private var task, skinTask, turnTask, deckTask: Task<Void,Never>?
    private var catalog: SDVXStageCatalog?
    private var selection: StageSelection?
    private var lastTick = -1
    private var wanted = 0.0, actorScale = 1.0, actorOffset = 0.0
    private var effects = true, isStill = false
    private var reader = RawFrameReader()
    private weak var surface: ChartCanvas?
    private(set) var picture: NSImage?
    private(set) var foreground: NSImage?
    private(set) var skin, turnEffects: SDVXSkin?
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
        turnTask?.cancel(); turnTask = nil; turnEffects = nil
        theme = selected
        guard let selected, let worker else {
            install(nil)
            return
        }
        if let cached = Self.skinCache.object(forKey:selected.key as NSString) {
            install(cached)
            loadTurns(data,theme:selected,worker:worker)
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
                self.loadTurns(data,theme:selected,worker:worker)
                if let warnings = atlas.warnings, !warnings.isEmpty { self.warning = warnings.map { tr($0) }.joined(separator:"\n") }
            } catch {
                if !Task.isCancelled {
                    self?.install(nil)
                    self?.warning = tr(error.localizedDescription)
                }
            }
        }
    }

    // VI and VII share the optional high-grade turn effects. Load them after
    // the playable field so a missing or slow archive never blocks the skin.
    private func loadTurns(_ data: SDVXStageCatalog, theme: SDVXStageCatalog.Theme, worker: Backend) {
        guard let key = theme.turn_key, !key.isEmpty else { return }
        if let cached = Self.skinCache.object(forKey:key as NSString) {
            turnEffects = cached
            return
        }
        turnTask = Task { [weak self] in
            try? await Task.sleep(for:.milliseconds(110))
            guard !Task.isCancelled,
                  let atlas = try? await worker.decoded(SDVXSkin.Atlas.self,"sdvx_skin",
                      ["audio":data.audio,"version":theme.id,"turns":true]),
                  !Task.isCancelled, atlas.key == key, !atlas.sprites.isEmpty,
                  let effects = try? await Task.detached(priority:.utility,operation:{ try SDVXSkin(atlas) }).value,
                  let self, !Task.isCancelled else { return }
            Self.skinCache.setObject(effects,forKey:key as NSString)
            self.turnEffects = effects
            self.surface?.needsDisplay = true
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
        if automatic, theme?.id == 4, theme?.has_controller != true, data.decks.contains("nemsys_0011") {
            name = "nemsys_0011"
        }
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

    func configure(_ surface: ChartCanvas, data: ChartTimeline, tuning: ChartTuning, offline: Bool = false) {
        guard let catalog = data.stage, let home = data.home else { return }
        let changed = self.catalog?.chart != catalog.chart
        if changed { stop() }
        self.surface = surface
        self.catalog = catalog
        hud.configure(surface, data:data, tuning:tuning)
        guard changed || selection != tuning.stage else {
            update(surface.position,visuals:tuning.chartVisuals,scale:tuning.actorSize/100,offset:tuning.actorOffset/100)
            return
        }
        let old = selection?.resolve(catalog)
        selection = tuning.stage
        loadSkin(catalog,selection:tuning.stage,worker:data.skinCore)
        let assets = tuning.stage.resolve(catalog)
        effects = tuning.chartVisuals
        actorScale = tuning.actorSize/100
        actorOffset = tuning.actorOffset/100
        wanted = surface.position
        updateDeck()
        // Offline frames are produced at exact chart timestamps by the movie worker.
        if offline { return }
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

    func update(_ seconds: Double, visuals: Bool, scale: Double, offset: Double) {
        wanted = seconds
        if actorScale != scale || actorOffset != offset { actorScale = scale; actorOffset = offset; lastTick = -1 }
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
            let time = wanted, visuals = effects, scale = actorScale, offset = actorOffset
            lastTick = Int(time*60)
            let reply = try await backend.request("sdvx_stage_frame",["seconds":time,"visuals":visuals,"actor_scale":scale,"actor_offset":offset])
            guard !Task.isCancelled, worker === backend else { return }
            if !isStill && (scale != actorScale || offset != actorOffset || visuals != effects || abs(time-wanted) > 0.25) { continue }
            if reply["kind"] as? String == "raw" {
                picture = try reader.image(decode(PreviewInfo.self,reply))
                foreground = try (reply["foreground"] as? [String:Any]).map { try reader.image(decode(PreviewInfo.self,$0)) }
                if loading || surface?.isAdvancing != true { surface?.needsDisplay = true }
            }
            if loading { loading = false }
        } while !isStill && lastTick != Int(wanted*60)
        task = nil
    }

    func movieOptions(_ tuning: ChartTuning) async throws -> [String:Any] {
        await skinTask?.value
        await turnTask?.value
        await deckTask?.value
        try Task.checkCancellation()
        guard let catalog, let selection else { return [:] }
        let assets = selection.resolve(catalog)
        var options = try await hud.movieOptions(tuning.display)
        options["audio"] = catalog.audio
        options["chart"] = catalog.chart
        options["version"] = theme?.id ?? 0
        options["background"] = assets.scene
        options["model"] = assets.actor
        options["visuals"] = effects
        options["actor_scale"] = actorScale
        options["actor_offset"] = actorOffset
        return options
    }

    func movieFrame(_ time: Double, background: NSImage?, foreground: NSImage?) async {
        if let background {
            picture = background
            self.foreground = foreground
            hasArt = true
        }
        if catalog?.deck_events.isEmpty == false {
            wanted = time
            updateDeck()
            await deckTask?.value
        }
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
        foreground = nil
        hasArt = false
        isStill = false
        lastTick = -1
        surface?.needsDisplay = true
    }

    func stop() {
        hud.stop()
        stopArt()
        skinTask?.cancel(); skinTask = nil
        turnTask?.cancel(); turnTask = nil; turnEffects = nil
        deckTask?.cancel(); deckTask = nil
        deck = nil; deckName = nil; skin = nil; theme = nil; displayedVersion = 0
        hasDeck = false
        catalog = nil; selection = nil; surface = nil
    }
}

import SwiftUI

struct SDVXProfile: Codable, Equatable {
    var visible = true, timer = true, seconds = 600
    var showChallenge = true, challenge = "none"
    var showRetry = true, retry = "none", vividRetry = "on"
    var avatar = 1, rank = 0, showID = true, id = "PLAYER"
    var showVF = true, vf = 0.0
    struct Choice: Decodable, Identifiable {
        let id: Int
        let title: String
        var label: String { title }
    }
}

private struct ProfileChoiceMenu: View {
    let title: String
    let items: [SDVXProfile.Choice]
    @Binding var value: Int
    @State private var search = ""
    @State private var open = false
    var body: some View {
        HStack {
            Toggle(title,isOn:Binding(get:{ value != -1 },set:{ value = $0 ? (items.first?.id ?? 0) : -1 }))
            if value != -1 {
                Button(items.first(where:{ $0.id == value })?.label ?? String(value)) {
                    search = ""
                    open = true
                }.lineLimit(1).popover(isPresented:$open) {
                    VStack {
                        TextField(title,text:$search)
                        List {
                            ForEach(items.filter { search.isEmpty || $0.label.localizedCaseInsensitiveContains(search) }) { item in
                                Button(item.label) { value = item.id; open = false }.buttonStyle(.plain)
                            }
                        }
                    }.padding(10).frame(width:280,height:315)
                }
                Spacer(minLength:0)
                Button { if let next = items.randomElement() { value = next.id } } label: { Image(systemName:"dice") }
                    .help(tr("重抽")).disabled(items.isEmpty)
            }
        }
    }
}

struct SDVXProfileOptions: View {
    @ObservedObject var live: ChartLive
    @ObservedObject var panel: SDVXProfilePanel
    @State private var expanded = false
    private var config: Binding<SDVXProfile> { live.binding.display.profile }

    @ViewBuilder private func rating(_ label:String, _ selection:Binding<String>) -> some View {
        Picker(label,selection:selection) {
            Text("—").tag("none")
            if panel.version != 5 { Text("BEST").tag("best") }
            Text("AAA").tag("aaa")
            Text("AAA+").tag("aaa_plus")
            Text("S").tag("s")
            Text("UC").tag("uc")
            Text("PUC").tag("puc")
        }.labelsHidden()
    }
    var body: some View {
        let p = config.wrappedValue
        DisclosureGroup(tr("玩家资料"),isExpanded:$expanded) {
            VStack(alignment:.leading,spacing:9) {
                Toggle(tr("玩家资料"),isOn:config.visible)
                if p.visible {
                    ProfileChoiceMenu(title:tr("头像"),items:panel.avatars,value:config.avatar)
                    HStack {
                        Toggle(tr("玩家 ID"),isOn:config.showID)
                        if p.showID {
                            TextField("PLAYER",text:config.id)
                            Button { config.id.wrappedValue = "PLAYER"+String(Int.random(in:100...999)) }
                                label:{ Image(systemName:"dice") }.help(tr("重抽"))
                        }
                    }
                    ProfileChoiceMenu(title:tr("段位"),items:panel.ranks,value:config.rank)
                    HStack {
                        Toggle("VF",isOn:config.showVF)
                        if p.showVF {
                            TextField("VF",value:Binding(get:{ p.vf },set:{ config.vf.wrappedValue = min(99.999,max(0,$0)) }),
                                      format:.number.precision(.fractionLength(3))).frame(width:74)
                        }
                    }
                }
                if live.tuning.display.track == 0 {
                    Divider()
                    Toggle("PREMIUM TIME",isOn:config.timer)
                    if p.timer {
                        HStack {
                            TextField("MM",value:Binding(get:{ p.seconds/60 },set:{ config.seconds.wrappedValue = 60*min(99,max(0,$0))+p.seconds%60 }),format:.number)
                            Text(tr("分钟"))
                            TextField("SS",value:Binding(get:{ p.seconds%60 },set:{ config.seconds.wrappedValue = p.seconds/60*60+min(59,max(0,$0)) }),format:.number)
                            Text(tr("秒"))
                        }
                    }
                    Toggle("CHALLENGE",isOn:config.showChallenge)
                    if p.showChallenge { rating("CHALLENGE",config.challenge) }
                    Toggle(panel.version == 7 ? "QUICK RETRY" : "AUTO QUICK RETRY",isOn:config.showRetry)
                    if p.showRetry {
                        if panel.version == 5 {
                            Picker("AUTO QUICK RETRY",selection:config.vividRetry) {
                                Text("ON").tag("on")
                                Text("OFF").tag("off")
                            }.labelsHidden()
                        } else { rating("QUICK RETRY",config.retry) }
                    }
                }
            }.toggleStyle(.switch).padding(.top,6)
        }.controlSize(.small)
    }
}

@MainActor final class SDVXProfilePanel: ObservableObject {
    @Published private(set) var avatars: [SDVXProfile.Choice] = []
    @Published private(set) var ranks: [SDVXProfile.Choice] = []
    private(set) var version = 0
    private(set) var images: SDVXSkin?
    private var job: Task<Void,Never>?
    private struct Key: Equatable {
        let path: String, version, avatar, rank: Int
        let id: String, vf: Double, challenge, retry: String
    }
    private var last: Key?
    func load(_ p:SDVXProfile, audio:String, version:Int, core:Backend, view:ChartCanvas) {
        let key = Key(path:audio,version:version,avatar:p.avatar,rank:p.rank,id:p.showID ? p.id : "",
                      vf:p.showVF ? p.vf : -1,challenge:version == 5 && p.challenge == "best" ? "none" : p.challenge,
                      retry:version == 5 ? p.vividRetry : p.retry)
        if key == last { return }
        job?.cancel()
        if last?.version != version { images = nil }
        last = key
        guard version >= 5 else { return }
        job = Task { [weak self, weak view] in
            do {
                try await Task.sleep(for:.milliseconds(120))
                let atlas = try await core.decoded(SDVXSkin.Atlas.self,"sdvx_profile",[
                    "audio":audio,"version":version,"avatar":p.avatar,"rank":p.rank,
                    "player_id":key.id,"vf":key.vf,"challenge":key.challenge,"retry":key.retry])
                try Task.checkCancellation()
                let sprites = try await Task.detached(priority:.userInitiated) { try SDVXSkin(atlas) }.value
                guard !Task.isCancelled, let self, last == key else { return }
                images = sprites
                self.version = version
                avatars = atlas.avatars ?? []
                ranks = atlas.ranks ?? []
                view?.needsDisplay = true
            } catch {
                if !Task.isCancelled { view?.stage?.reportHUD(error) }
            }
        }
    }

    func stop() {
        job?.cancel()
        images = nil
        last = nil
    }

    func draw(_ p:SDVXProfile, time:Double, premium:Bool, context:CGContext) {
        guard let images else { return }
        func piece(_ key:String, _ rect:CGRect? = nil) {
            guard let image = images[key] else { return }
            let b: CGRect
            if let rect { b = rect }
            else if let r = images.layout[key], r.count == 4 { b = CGRect(x:r[0],y:r[1],width:r[2],height:r[3]) }
            else { return }
            context.saveGState()
            context.setAlpha(1)
            context.translateBy(x:b.minX,y:b.maxY)
            context.scaleBy(x:1,y:-1)
            context.draw(image,in:CGRect(origin:.zero,size:b.size))
            context.restoreGState()
        }
        if p.visible { piece("profile") }
        guard premium else { return }
        if p.showChallenge { piece("challenge") }
        if p.showRetry { piece("retry") }
        if p.timer, let box = images.layout["timer_digits"], box.count == 4 {
            piece("timer")
            let seconds = max(0,p.seconds-Int(time))
            let text = String(format:"%02d:%02d",seconds/60,seconds%60)
            let w = box[2]/5
            for (i,c) in text.enumerated() {
                piece(c == ":" ? "timer_colon" : "timer_\(c)",CGRect(x:box[0]+Double(i)*w,y:box[1],width:w,height:box[3]))
            }
        }
    }
}

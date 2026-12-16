import SwiftUI
import ImageIO
import UniformTypeIdentifiers

struct SongDetails: Decodable {
    struct Chart: Decodable, Identifiable {
        let id, count, holds, scratch, fx, lasers, chain, max_ex, bars, pages, per_page: Int
        let seconds: Double
        let label, bpm: String
        let jacket, radar_image: String?
        var time: String { String(format:"%d:%02d",Int(seconds)/60,Int(seconds)%60) }
        func range(_ page:Int) -> String {
            "\(1+per_page*page)–\(min(bars,(page+1)*per_page))"
        }
    }
    let game, code, title, artist, genre: String
    let jacket: String?
    let default_chart: Int
    let charts: [Chart]
    let warnings: [String]
}

private struct ChartPage: Equatable, Hashable {
    var chart: Int
    var page: Int = 0
}

// Decode eagerly off the main thread. Keep only the current page resident.
private func sheetImage(_ path: String) async -> CGImage? {
    await Task.detached(priority:.userInitiated) {
        guard let source = CGImageSourceCreateWithURL(URL(fileURLWithPath:path) as CFURL,nil) else { return nil }
        return CGImageSourceCreateImageAtIndex(source,0,[kCGImageSourceShouldCacheImmediately:true] as CFDictionary)
    }.value
}

struct SongDetailsView: View {
    @ObservedObject var model: ViewerModel
    @State private var details: SongDetails?
    @State private var selection: ChartPage?
    @State private var sheet: CGImage?
    @State private var jacket: CGImage?
    @State private var chartRadar: CGImage?
    @State private var radarVisible = false
    @State private var zoom = 1.0
    @State private var failure = ""
    @State private var saving = false

    var body: some View {
        VStack(alignment:.leading,spacing:0) {
            if let details {
                let chart = details.charts.first { $0.id == selection?.chart }
                heading(details,chart:chart)
                if let chart {
                    stats(details.game,chart:chart)
                    Divider()
                    controls(details,chart:chart)
                }
                if let warning = details.warnings.first {
                    Label(tr(warning),systemImage:"info.circle").font(.caption).padding(8)
                }
            }
            ZStack {
                Color(nsColor:.underPageBackgroundColor)
                if !failure.isEmpty {
                    Text(tr(failure)).foregroundStyle(.secondary).textSelection(.enabled).padding()
                } else if let sheet {
                    GeometryReader { bounds in
                        ScrollView(zoom == 1 ? .vertical : [.horizontal,.vertical]) {
                            Image(decorative:sheet,scale:1)
                                .resizable().interpolation(.high).scaledToFit()
                                .frame(width:zoom == 1 ? nil : bounds.size.width*zoom)
                                .accessibilityLabel(tr("谱面图片"))
                                .help(tr("由下往上读谱"))
                        }.id(selection)
                    }
                } else if details?.charts.isEmpty == true {
                    Text(tr("无可用谱面")).foregroundStyle(.secondary)
                } else {
                    ProgressView().controlSize(.small)
                }
            }
        }
        .frame(maxWidth:.infinity,maxHeight:.infinity)
        .accessibilityIdentifier("song.details")
        .task { await load() }
        .task(id:selection) { if let selection { await loadPage(selection) } }
    }

    private func heading(_ data: SongDetails, chart: SongDetails.Chart?) -> some View {
        HStack(spacing:12) {
            if let jacket {
                Image(decorative:jacket,scale:1).resizable().scaledToFit()
                    .frame(maxWidth:99,maxHeight:78).clipShape(RoundedRectangle(cornerRadius:5))
            }
            VStack(alignment:.leading,spacing:4) {
                Text([data.game,data.code,data.genre].filter { !$0.isEmpty }.joined(separator:"  ·  "))
                    .font(.caption.weight(.semibold)).foregroundStyle(.secondary)
                Text(verbatim:data.title).font(.title2.weight(.semibold)).textSelection(.enabled)
                    .help(data.title)
                if !data.artist.isEmpty {
                    Text(verbatim:data.artist).font(.callout).textSelection(.enabled).help(data.artist)
                }
            }.lineLimit(1)
            Spacer(minLength:0)
            if let chartRadar {
                Button { radarVisible.toggle() } label: {
                    Image(decorative:chartRadar,scale:1).resizable().scaledToFit()
                        .frame(width:110).clipShape(RoundedRectangle(cornerRadius:6))
                }
                .buttonStyle(.plain).help(tr("乐曲雷达")).accessibilityLabel(tr("乐曲雷达"))
                .popover(isPresented:$radarVisible) {
                    Image(decorative:chartRadar,scale:1).resizable().frame(width:375,height:258)
                }
            }
        }
        .frame(height:80).padding(.horizontal,14).padding(.top,10)
        .task(id:chart?.id) {
            let path = chart?.jacket ?? data.jacket
            let cover = await sheetImageIfPresent(path)
            let radar = await sheetImageIfPresent(chart?.radar_image)
            guard !Task.isCancelled else { return }
            jacket = cover
            chartRadar = radar
        }
    }

    private func sheetImageIfPresent(_ path: String?) async -> CGImage? {
        guard let path else { return nil }
        return await sheetImage(path)
    }

    private func metric(_ name:String, _ value:String) -> some View {
        VStack(alignment:.leading,spacing:3) {
            Text(name).font(.caption2.weight(.medium)).foregroundStyle(.secondary)
            Text(value).monospacedDigit().font(.callout.weight(.semibold))
        }.lineLimit(1).fixedSize()
    }

    private func stats(_ game: String, chart:SongDetails.Chart) -> some View {
        let timing = HStack(spacing:16) {
            metric("BPM",chart.bpm)
            metric(tr("小节"),String(chart.bars))
            metric(tr("时长"),chart.time)
            if game=="SDVX" { metric("CHAIN",String(chart.chain)) }
            else { metric("NOTES",String(chart.count)) }
        }
        let notes = HStack(spacing:16) {
            if game=="SDVX" {
                metric("BT / FX","\(chart.count-chart.fx) / \(chart.fx)")
                metric(tr("激光"),String(chart.lasers))
            } else {
                metric(tr("转盘"),String(chart.scratch))
            }
            metric(tr("长条"),String(chart.holds))
            metric("MAX EX",String(chart.max_ex))
        }
        return ViewThatFits(in:.horizontal) {
            HStack(spacing:16) { timing; notes }
            VStack(alignment:.leading,spacing:8) { timing; notes }
        }.padding(.horizontal,14).padding(.vertical,10)
    }

    private func controls(_ data: SongDetails, chart: SongDetails.Chart) -> some View {
        let page = selection?.page ?? 0
        let difficulty = Picker(tr("选择难度"),selection:Binding(get:{chart.id},set:{i in selection = ChartPage(chart:i)})) {
            ForEach(data.charts) { Text(verbatim:tr($0.label)).tag($0.id) }
        }.labelsHidden().fixedSize().accessibilityIdentifier("sheet.chart")
        let navigation = HStack(spacing:6) {
            if chart.pages>1 {
                Button { selection?.page -= 1 } label: { Image(systemName:"chevron.left") }
                    .disabled(page==0).help(tr("上一页"))
                Menu(chart.range(page)) {
                    ForEach(0..<chart.pages,id:\.self) { i in
                        Button(chart.range(i)) { selection?.page = i }
                    }
                }.frame(width:88).monospacedDigit().help(tr("小节"))
                Button { selection?.page += 1 } label: { Image(systemName:"chevron.right") }
                    .disabled(page+1>=chart.pages).help(tr("下一页"))
            }
        }
        let actions = HStack(spacing:6) {
            Button { zoom = max(1,zoom-0.5) } label: { Image(systemName:"minus.magnifyingglass") }
                .disabled(zoom<=1).help(tr("缩小"))
            Button { zoom = min(4,zoom+0.5) } label: { Image(systemName:"plus.magnifyingglass") }
                .disabled(zoom>=4).help(tr("放大"))
            Button { export(data,chart:chart) } label: {
                if saving {
                    ProgressView().controlSize(.mini)
                } else {
                    Label("PNG",systemImage:"square.and.arrow.up")
                }
            }.help(tr("导出整张谱面")).disabled(saving)
        }
        return ViewThatFits(in:.horizontal) {
            HStack(spacing:10) { difficulty; navigation; Spacer(minLength:0); actions }
            VStack(alignment:.leading,spacing:8) {
                HStack { difficulty; Spacer(minLength:0); actions }
                if chart.pages>1 { navigation }
            }
        }.controlSize(.small).padding(.horizontal,12).padding(.vertical,10)
    }

    private func load() async {
        do {
            let result = try await model.decodedRequest(SongDetails.self,"song_details")
            try Task.checkCancellation()
            details = result
            selection = result.charts.isEmpty ? nil : ChartPage(chart:result.default_chart)
        } catch { if !Task.isCancelled { failure = error.localizedDescription } }
    }

    private func loadPage(_ item: ChartPage) async {
        struct Page: Decodable { let path: String }
        failure = ""
        sheet = nil
        do {
            try await Task.sleep(for:.milliseconds(40))
            let page = try await model.decodedRequest(Page.self,"song_sheet",["chart":item.chart,"page":item.page])
            try Task.checkCancellation()
            let image = await sheetImage(page.path)
            try Task.checkCancellation()
            guard let image else { throw BackendError(message:"读取失败") }
            sheet = image
        } catch { if !Task.isCancelled { failure = error.localizedDescription } }
    }

    private func export(_ data: SongDetails, chart: SongDetails.Chart) {
        let panel = NSSavePanel()
        panel.allowedContentTypes = [.png]
        panel.title = tr("导出整张谱面")
        let name = [data.game,data.code,chart.label.replacingOccurrences(of:" ",with:"_"),"chart"].joined(separator:"_")
        panel.nameFieldStringValue = exportName(name,replaced:model.modified)+".png"
        let revision = model.packageRevision
        guard panel.runModal() == .OK, let url = panel.url, revision==model.packageRevision else { return }
        saving = true
        Task { @MainActor in
            defer { saving = false }
            guard revision == model.packageRevision else { return }
            model.status = "正在导出…"
            do {
                _ = try await model.request("export_song_sheet",["chart":chart.id,"target":url.path])
                if revision == model.packageRevision { model.status = "已导出：\(url.path)" }
            } catch { if revision == model.packageRevision { model.fail(error) } }
        }
    }
}

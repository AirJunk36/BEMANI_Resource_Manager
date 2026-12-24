import AppKit
import SwiftUI
import UniformTypeIdentifiers

struct BmsImportView: View {
    struct Slot: Decodable, Identifiable { let id: Int; let name: String }
    struct Chart: Decodable, Identifiable {
        let path: String
        let file: String
        let notes: Int
        var slot: Int
        var level: Int
        var included: Bool
        let table_level: String
        let slots: [Slot]
        var id: String { path }

        func keepingEdits(_ current: Chart, from original: Chart) -> Chart {
            var result = self
            if current.slot != original.slot && slots.contains(where: { $0.id == current.slot }) { result.slot = current.slot }
            if current.included != original.included { result.included = current.included }
            if current.level != original.level { result.level = current.level }
            return result
        }
    }
    struct Source: Decodable {
        let title: String
        let artist: String
        let version: Int
        let default_id: Int?
        let occupied: [Int]
        let table_matches: Int?
        var charts: [Chart]
        let warnings: [String]
    }
    struct Result: Decodable { let folder: String; let warnings: [String] }

    let home: URL
    @Environment(\.dismiss) private var dismiss
    @State private var folder = ""
    @State private var database = ""
    @State private var output = ""
    @State private var tableURL = ""
    @State private var source: Source?
    @State private var charts: [Chart] = []
    @State private var previewChart: Chart?
    @State private var occupied: Set<Int> = []
    @State private var songID = ""
    @State private var includeBga = true
    @State private var busy = false
    @State private var message = ""
    @State private var result: Result?

    private var number: Int? { Int(songID.trimmingCharacters(in: .whitespacesAndNewlines)) }
    private var validID: Bool { number.map { (1...99999).contains($0) && !occupied.contains($0) } == true }
    private var selectedCharts: [Chart] { charts.filter(\.included) }
    private var uniqueSlots: Bool { Set(selectedCharts.map(\.slot)).count == selectedCharts.count }
    private var defaultDatabase: String {
        let core = Backend.embeddedCore(near: home) ?? home
        let location = core.appendingPathComponent("bms-reference/data/info/0/music_data.bin")
        return FileManager.default.fileExists(atPath: location.path) ? tr("内置 IIDX 34 曲库") : ""
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(tr("转换 BMS")).font(.headline)
            Group {
                picker("BMS 文件夹", folder) {
                    if let path = choose(folder: true) {
                        let reset = folder != path
                        folder = path
                        Task { await readSource(reset:reset) }
                    }
                }
                HStack {
                    picker("参考曲库", database.isEmpty ? defaultDatabase : database) {
                        if let file = choose() { database = file; Task { await readSource() } }
                    }
                    if !database.isEmpty && !defaultDatabase.isEmpty {
                        Button(tr("用内置曲库")) { database = ""; Task { await readSource() } }
                    }
                }
                picker("输出文件夹", output) {
                    if let path = choose(folder: true) { output = path; Task { await readSource() } }
                }
                HStack {
                    Text(tr("联网难度表")).frame(width: 112, alignment: .leading)
                    TextField("https://", text: $tableURL)
                    Button(tr("获取难度表")) { Task { await readSource(table: true) } }
                        .disabled(folder.isEmpty || tableURL.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }.disabled(busy)
            if let source {
                Text([source.title, source.artist, "IIDX \(source.version)"].filter { !$0.isEmpty }.joined(separator: " · "))
                    .lineLimit(2)
                if !source.warnings.isEmpty {
                    ScrollView {
                        Text(source.warnings.map(tr).joined(separator:"\n"))
                            .font(.caption).textSelection(.enabled).frame(maxWidth:.infinity,alignment:.leading)
                    }.frame(maxHeight:52)
                }
            }
            if !charts.isEmpty {
                List($charts) { $chart in
                    HStack {
                        Toggle(isOn: $chart.included) {
                            Text(chart.file).lineLimit(1).truncationMode(.middle)
                        }.frame(maxWidth: .infinity, alignment: .leading)
                        if !chart.table_level.isEmpty {
                            Text(chart.table_level).font(.caption).foregroundStyle(.secondary)
                        }
                        Picker(tr("难度槽"), selection: $chart.slot) {
                            ForEach(chart.slots) { slot in Text(slot.name).tag(slot.id) }
                        }.labelsHidden().frame(width: 156)
                        Stepper("\(tr("等级")) \(chart.level)", value: $chart.level, in: 1...12).fixedSize()
                        Button(tr("预览")) { previewChart = chart }
                            .buttonStyle(.bordered).controlSize(.small).help(tr("预览谱面"))
                    }
                }.frame(minHeight: 104, maxHeight: 225).disabled(busy)
                HStack {
                    Text(tr("歌曲编号"))
                    TextField("", text: $songID).frame(width: 90)
                    if let number, occupied.contains(number) {
                        Text(tr("歌曲编号已被占用")).foregroundStyle(.red)
                    } else if !validID {
                        Text("1–99999").foregroundStyle(.secondary)
                    }
                    Spacer()
                    Toggle(tr("导出视频 BGA"), isOn: $includeBga)
                }.disabled(busy)
                if !uniqueSlots { Text(tr("难度槽重复")).foregroundStyle(.red) }
            }
            if busy { ProgressView(tr(message)).controlSize(.small) }
            else if !message.isEmpty { Text(tr(message)).foregroundStyle(.secondary).textSelection(.enabled) }
            if let result, !result.warnings.isEmpty {
                Text(result.warnings.map(tr).joined(separator: "\n")).font(.caption).foregroundStyle(.secondary)
            }
            HStack {
                if let result {
                    Button(tr("打开输出文件夹")) { NSWorkspace.shared.open(URL(fileURLWithPath: result.folder)) }
                }
                Spacer()
                Button(tr("关闭")) { dismiss() }.keyboardShortcut(.cancelAction).disabled(busy)
                Button(tr("导出 Omnimix 包")) { Task { await export() } }
                    .keyboardShortcut(.defaultAction).disabled(busy || !validID || !uniqueSlots || selectedCharts.isEmpty || output.isEmpty)
            }
        }
        .padding(20).frame(width: 680)
        .interactiveDismissDisabled(busy)
        .sheet(item:$previewChart) { chart in
            BmsChartPreview(home:home, path:chart.path)
        }
    }

    private func picker(_ label: String, _ value: String, action: @escaping () -> Void) -> some View {
        HStack {
            Text(tr(label)).frame(width: 112, alignment: .leading)
            Text(value.isEmpty ? tr("请选择") : value).lineLimit(1).truncationMode(.middle).help(value)
            Spacer()
            Button(tr("选择…"), action: action)
        }
    }

    private func choose(folder: Bool = false) -> String? {
        let panel = NSOpenPanel()
        panel.canChooseFiles = !folder
        panel.canChooseDirectories = folder
        if !folder, let type = UTType(filenameExtension: "bin") { panel.allowedContentTypes = [type] }
        return panel.runModal() == .OK ? panel.url?.path : nil
    }

    private func readSource(table: Bool = false, reset: Bool = false) async {
        if reset { source = nil; charts = []; occupied = []; songID = "" }
        result = nil; message = ""
        guard !folder.isEmpty else { return }
        guard !database.isEmpty || !defaultDatabase.isEmpty else {
            message = "内置曲库不可用，请选择参考曲库"
            return
        }
        busy = true; message = table ? "正在获取难度表…" : "正在读取 BMS…"
        defer { busy = false }
        do {
            let worker = try Backend(home: home, background: true)
            defer { worker.stop() }
            var info = try await worker.decoded(Source.self, "bms_import_info", [
                "folder": folder, "database": database, "output": output, "table_url": table ? tableURL : ""
            ])
            let previous = Dictionary(uniqueKeysWithValues:(source?.charts ?? []).map { ($0.id,$0) })
            let edited = Dictionary(uniqueKeysWithValues:charts.map { ($0.id,$0) })
            if !table {
                info.charts = info.charts.map { chart in
                    guard let old = previous[chart.id], old.slots.map(\.id) == chart.slots.map(\.id) else { return chart }
                    return old
                }
            }
            charts = info.charts.map { chart in
                guard let old = previous[chart.id], let current = edited[chart.id] else { return chart }
                return chart.keepingEdits(current,from:old)
            }
            if songID.isEmpty || number == source?.default_id { songID = info.default_id.map(String.init) ?? "" }
            source = info; occupied = Set(info.occupied)
            message = info.table_matches.map { "已匹配难度表中的 \($0) 张谱面" } ?? ""
        } catch {
            if !table { source = nil; charts = []; occupied = [] }
            message = error.localizedDescription
        }
    }

    private func export() async {
        guard validID, let number, uniqueSlots, !selectedCharts.isEmpty else { return }
        busy = true; result = nil; message = "正在转换 BMS…"
        defer { busy = false }
        do {
            let worker = try Backend(home: home, background: true)
            defer { worker.stop() }
            let rows: [[String: Any]] = selectedCharts.map { ["path": $0.path, "slot": $0.slot, "level": $0.level] }
            let args: [String: Any] = ["charts": rows, "database": database, "song_id": number,
                                       "output": output, "include_bga": includeBga]
            let report = try await worker.decoded(Result.self, "bms_export", args)
            result = report; occupied.insert(number); message = "已导出：" + report.folder
        } catch { message = error.localizedDescription }
    }
}

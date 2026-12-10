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
        let slots: [Slot]
        var id: String { path }
    }
    struct Source: Decodable {
        let title: String
        let artist: String
        let version: Int
        let default_id: Int?
        let occupied: [Int]
        let charts: [Chart]
    }
    struct Result: Decodable { let folder: String; let warnings: [String] }

    let home: URL
    @Environment(\.dismiss) private var dismiss
    @State private var paths: [String] = []
    @State private var database = ""
    @State private var output = ""
    @State private var source: Source?
    @State private var charts: [Chart] = []
    @State private var occupied: Set<Int> = []
    @State private var songID = ""
    @State private var includeBga = true
    @State private var busy = false
    @State private var message = ""
    @State private var result: Result?

    private var number: Int? { Int(songID.trimmingCharacters(in: .whitespacesAndNewlines)) }
    private var validID: Bool { number.map { (1...99999).contains($0) && !occupied.contains($0) } == true }
    private var uniqueSlots: Bool { Set(charts.map(\.slot)).count == charts.count }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(tr("转换 BMS")).font(.headline)
            Group {
                picker("BMS 谱面", paths.map { URL(fileURLWithPath: $0).lastPathComponent }.joined(separator: " · ")) {
                    let files = choose(["bms", "bme", "bml"], multiple: true)
                    if !files.isEmpty { paths = files; Task { await readSource() } }
                }
                picker("参考曲库", database) {
                    if let file = choose(["bin"]).first { database = file; Task { await readSource() } }
                }
                picker("输出文件夹", output) {
                    if let folder = choose([], folder: true).first { output = folder; result = nil }
                }
            }.disabled(busy)
            if let source {
                Text([source.title, source.artist, "IIDX \(source.version)"].filter { !$0.isEmpty }.joined(separator: " · "))
                    .lineLimit(2)
            }
            if !charts.isEmpty {
                List($charts) { $chart in
                    HStack {
                        Text(chart.file).lineLimit(1).truncationMode(.middle).frame(maxWidth: .infinity, alignment: .leading)
                        Picker(tr("难度槽"), selection: $chart.slot) {
                            ForEach(chart.slots) { slot in Text(slot.name).tag(slot.id) }
                        }.labelsHidden().frame(width: 156)
                        Stepper("\(tr("等级")) \(chart.level)", value: $chart.level, in: 1...12).fixedSize()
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
                    .keyboardShortcut(.defaultAction).disabled(busy || !validID || !uniqueSlots || charts.isEmpty || output.isEmpty)
            }
        }
        .padding(20).frame(width: 680)
        .interactiveDismissDisabled(busy)
    }

    private func picker(_ label: String, _ value: String, action: @escaping () -> Void) -> some View {
        HStack {
            Text(tr(label)).frame(width: 112, alignment: .leading)
            Text(value.isEmpty ? tr("请选择") : value).lineLimit(1).truncationMode(.middle).help(value)
            Spacer()
            Button(tr("选择…"), action: action)
        }
    }

    private func choose(_ extensions: [String], multiple: Bool = false, folder: Bool = false) -> [String] {
        let panel = NSOpenPanel()
        panel.canChooseFiles = !folder
        panel.canChooseDirectories = folder
        panel.allowsMultipleSelection = multiple
        panel.allowedContentTypes = extensions.compactMap { UTType(filenameExtension: $0) }
        guard panel.runModal() == .OK else { return [] }
        return panel.urls.map(\.path)
    }

    private func readSource() async {
        source = nil; charts = []; occupied = []; songID = ""; result = nil; message = ""
        guard !paths.isEmpty, !database.isEmpty else { return }
        busy = true; message = "正在读取 BMS…"
        defer { busy = false }
        do {
            let worker = try Backend(home: home, background: true)
            defer { worker.stop() }
            let info = try await worker.decoded(Source.self, "bms_import_info", ["charts": paths, "database": database])
            source = info; charts = info.charts; occupied = Set(info.occupied)
            songID = info.default_id.map(String.init) ?? ""; message = ""
        } catch { message = error.localizedDescription }
    }

    private func export() async {
        guard validID, let number, uniqueSlots else { return }
        busy = true; result = nil; message = "正在转换 BMS…"
        defer { busy = false }
        do {
            let worker = try Backend(home: home, background: true)
            defer { worker.stop() }
            let rows: [[String: Any]] = charts.map { ["path": $0.path, "slot": $0.slot, "level": $0.level] }
            let args: [String: Any] = ["charts": rows, "database": database, "song_id": number,
                                       "output": output, "include_bga": includeBga]
            let report = try await worker.decoded(Result.self, "bms_export", args)
            result = report; message = "已导出：" + report.folder
        } catch { message = error.localizedDescription }
    }
}

import SwiftUI

enum ExternalAssetMode: String, Codable {
    case auto, manual, off

    var title: String {
        switch self {
        case .auto: "自动"
        case .manual: "自选"
        case .off: "关闭补齐"
        }
    }
}

struct ExternalAssetSettings: Decodable {
    var mode: ExternalAssetMode
    var paths: [String]
}

struct ExternalAssetCandidate: Decodable, Identifiable {
    let path: String
    let relative: String
    let matches: [String]
    var id: String { path }
}

struct ExternalAssetCatalog: Decodable {
    let paths: [String]
    let candidates: [ExternalAssetCandidate]
}

struct ExternalAssetUpdate: Decodable {
    let external_assets: ExternalAssetSettings
    let animations: [AnimationItem]
}

struct ExternalAssetPicker: View {
    @ObservedObject var model: ViewerModel
    @Environment(\.dismiss) private var dismiss
    @State private var candidates: [ExternalAssetCandidate]?
    @State private var selected: [String] = []
    @State private var errorText: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text(tr("自选外部素材")).font(.headline)
            if let candidates, !candidates.isEmpty {
                List(candidates) { item in
                    Toggle(isOn: Binding(get: { selected.contains(item.path) }, set: { shown in
                        selected.removeAll { $0 == item.path }
                        if shown { selected.append(item.path) }
                    })) {
                        VStack(alignment: .leading, spacing: 3) {
                            Text(item.relative).lineLimit(1).truncationMode(.middle)
                            Text(item.matches.prefix(3).joined(separator: " · "))
                                .font(.caption).foregroundStyle(.secondary).lineLimit(1)
                        }.help(item.matches.joined(separator: "\n"))
                    }.toggleStyle(.checkbox)
                }
                Text(tr("按勾选顺序匹配外部素材。")).font(.caption).foregroundStyle(.secondary)
            } else {
                Group {
                    if let errorText { Text(tr(errorText)) }
                    else if candidates != nil { Text(tr("未找到匹配的外部素材")) }
                    else { ProgressView(tr("正在查找外部素材…")) }
                }.frame(maxWidth: .infinity, maxHeight: .infinity)
            }
            HStack {
                Spacer()
                Button(tr("取消")) { dismiss() }.keyboardShortcut(.cancelAction)
                Button(tr("应用")) {
                    let paths = selected
                    dismiss()
                    Task { await model.setExternalAssets(.manual, paths: paths) }
                }.keyboardShortcut(.defaultAction).disabled(selected.isEmpty)
            }
        }
        .padding(18).frame(width: 560, height: 360)
        .task {
            do {
                let catalog = try await model.externalAssetChoices()
                let offered = Set(catalog.candidates.map(\.path))
                selected = catalog.paths.filter { offered.contains($0) }
                candidates = catalog.candidates
            } catch { errorText = error.localizedDescription }
        }
    }
}

import AppKit
import SwiftUI

/// A stable table keeps large packages out of SwiftUI's per-frame List diff.
struct PackageList: NSViewRepresentable {
    @ObservedObject var model: ViewerModel
    let language: String

    func makeCoordinator() -> Coordinator { Coordinator(model) }

    func makeNSView(context: Context) -> NSScrollView {
        let scroll = NSScrollView()
        scroll.hasVerticalScroller = true
        scroll.autohidesScrollers = true
        let table = NSTableView()
        table.addTableColumn(NSTableColumn(identifier: .init("item")))
        table.headerView = nil
        table.style = .inset
        table.floatsGroupRows = false
        table.setAccessibilityIdentifier("package.contents")
        table.rowHeight = 24
        table.columnAutoresizingStyle = .uniformColumnAutoresizingStyle
        table.allowsEmptySelection = true
        table.dataSource = context.coordinator
        table.delegate = context.coordinator
        scroll.documentView = table
        return scroll
    }

    func updateNSView(_ scroll: NSScrollView, context: Context) {
        guard let table = scroll.documentView as? NSTableView else { return }
        context.coordinator.update(table, language: language)
    }

    @MainActor final class Coordinator: NSObject, NSTableViewDataSource, NSTableViewDelegate {
        private struct Row {
            let name: String
            let id: String?
            var icon: String? = nil
            var detail = ""
        }
        private let model: ViewerModel
        private var rows: [Row] = []
        private var collapsed: Set<String> = []
        private var revision = -1, search = "", language = ""
        private var packagePath: String?
        private var selection: String?
        private var applying = false
        private weak var table: NSTableView?
        init(_ model: ViewerModel) { self.model = model }

        func update(_ table: NSTableView, language: String) {
            let reload = self.table !== table || revision != model.packageRevision || search != model.assetSearch || self.language != language
            guard reload || selection != model.selectedItem else { return }
            selection = model.selectedItem
            applying = true
            defer { applying = false }
            if reload {
                self.table = table
                if packagePath != model.package?.path {
                    packagePath = model.package?.path
                    if model.isSongPreview || model.isSongDetails { collapsed.remove("预览") }
                }
                self.language = language
                revision = model.packageRevision
                search = model.assetSearch
                rebuild()
                table.setAccessibilityLabel(tr("包内素材"))
                table.reloadData()
            }
            let current = rows.indices.contains(table.selectedRow) ? rows[table.selectedRow].id : nil
            guard current != model.selectedItem else { return }
            if let id = model.selectedItem, let index = rows.firstIndex(where: { $0.id == id }) {
                table.selectRowIndexes(IndexSet(integer: index), byExtendingSelection: false)
                // Keep the first item's heading visible when switching sections.
                let first = index > 0 && rows[index-1].id == nil ? index-1 : index
                table.scrollToVisible(table.rect(ofRow: first).union(table.rect(ofRow: index)))
            } else if table.selectedRow >= 0 {
                table.deselectAll(nil)
            }
        }

        private func rebuild() {
            rows.removeAll(keepingCapacity: true)
            guard let package = model.package else { return }
            func matches(_ name: String) -> Bool { search.isEmpty || name.localizedCaseInsensitiveContains(search) }
            func section(_ group: String, _ items: [Row]) {
                guard !items.isEmpty else { return }
                let hidden = search.isEmpty && collapsed.contains(group)
                rows.append(Row(name: group, id: nil, icon: hidden ? "chevron.right" : "chevron.down",
                                detail: "\(tr(group)) · \(items.count)"))
                if !hidden { rows.append(contentsOf: items) }
            }
            if model.hasSongPreview {
                section("预览", [
                    Row(name:tr("完整乐曲预览"),id:"song",icon:"music.note.list"),
                    Row(name:tr("乐曲资料"),id:"songDetails",icon:"music.note.square.stack")
                ].filter { matches($0.name) })
            }
            section("动画", package.animations.compactMap { a in
                let name = a.localizedName
                return matches(name) ? Row(name: name, id: "a:\(a.id)", icon: "play.rectangle") : nil
            })
            var groups: [String: [Row]] = [:]
            for asset in package.assets where matches(asset.name) {
                groups[asset.kind, default: []].append(Row(name: asset.name, id: "f:\(asset.id)", detail: asset.details))
            }
            for kind in ["图片", "图集", "音频", "音频包", "视频", "文件"] {
                if let items = groups.removeValue(forKey: kind) { section(kind, items) }
            }
            for kind in groups.keys.sorted() { section(kind, groups[kind] ?? []) }
        }

        @objc private func toggle(_ sender: NSButton) {
            guard let table, rows.indices.contains(sender.tag), rows[sender.tag].id == nil else { return }
            let name = rows[sender.tag].name
            if !collapsed.insert(name).inserted { collapsed.remove(name) }
            revision = -1
            update(table, language: language)
        }

        func numberOfRows(in tableView: NSTableView) -> Int { rows.count }
        func tableView(_ tableView: NSTableView, shouldSelectRow row: Int) -> Bool { rows[row].id != nil }
        func tableView(_ tableView: NSTableView, isGroupRow row: Int) -> Bool { rows[row].id == nil }

        func tableView(_ tableView: NSTableView, viewFor column: NSTableColumn?, row: Int) -> NSView? {
            let item = rows[row]
            if item.id == nil {
                let id = NSUserInterfaceItemIdentifier("category")
                let button = tableView.makeView(withIdentifier: id, owner: self) as? NSButton
                    ?? NSButton(title: "", target: self, action: #selector(toggle(_:)))
                button.identifier = id
                button.setAccessibilityIdentifier("category.\(item.name)")
                button.tag = row
                button.title = item.detail
                button.isBordered = false
                button.alignment = .left
                button.font = .systemFont(ofSize: 11, weight: .semibold)
                button.imagePosition = .imageLeading
                button.image = item.icon.flatMap { NSImage(systemSymbolName: $0, accessibilityDescription: nil) }
                button.contentTintColor = .secondaryLabelColor
                button.cell?.setAccessibilityIdentifier("category.\(item.name)")
                button.cell?.setAccessibilityLabel(item.detail)
                return button
            }
            let id = NSUserInterfaceItemIdentifier("asset")
            let cell = tableView.makeView(withIdentifier: id, owner: self) as? NSTableCellView ?? NSTableCellView()
            if cell.textField == nil {
                cell.identifier = id
                let label = NSTextField(labelWithString: "")
                label.lineBreakMode = .byTruncatingMiddle
                label.setContentCompressionResistancePriority(.defaultLow, for: .horizontal)
                let icon = NSImageView()
                icon.contentTintColor = .controlAccentColor
                let stack = NSStackView(views: [icon, label])
                stack.spacing = 6
                stack.translatesAutoresizingMaskIntoConstraints = false
                cell.addSubview(stack)
                cell.imageView = icon
                cell.textField = label
                NSLayoutConstraint.activate([stack.leadingAnchor.constraint(equalTo: cell.leadingAnchor, constant: 4),
                    stack.trailingAnchor.constraint(lessThanOrEqualTo: cell.trailingAnchor, constant: -4),
                    stack.centerYAnchor.constraint(equalTo: cell.centerYAnchor)])
            }
            cell.textField?.stringValue = item.name
            cell.imageView?.image = item.icon.flatMap { NSImage(systemSymbolName: $0, accessibilityDescription: nil) }
            cell.imageView?.isHidden = item.icon == nil
            cell.toolTip = item.detail.isEmpty ? item.name : tr(item.detail)
            return cell
        }
        func tableViewSelectionDidChange(_ notification: Notification) {
            guard !applying, let table, rows.indices.contains(table.selectedRow),
                  let id = rows[table.selectedRow].id, model.selectedItem != id else { return }
            model.selectedItem = id
        }
    }
}

import AppKit
import SwiftUI

@main
struct MacLocalizationSmoke {
    @MainActor static func main() async throws {
        NSApplication.shared.setActivationPolicy(.accessory)
        let language=AppLanguage.shared
        let old=language.code
        defer { language.code=old }
        language.code="en"
        guard tr("资源库")=="Library",tr("副本 · 3 次修改")=="Copy · 3 changes",
              tr("播放失败：请选择有效谱面")=="Playback failed: Choose a valid chart",
              tr("原始：30 帧；预览：60 帧")=="Source: 30 frames; preview: 60 frames",
              tr("ICARUS")=="ICARUS" else { fatalError("English interface lookup/interpolation") }
        guard tr("2DX 第 17 个音频头无效")=="Invalid audio header for 2DX track 17",
              tr("播放失败：2DX 加密头被截断")=="Playback failed: Truncated encrypted 2DX header",
              tr("媒体转换失败：ffmpeg detail\n2DX 音频范围无效")=="Media conversion failed: ffmpeg detail\nInvalid 2DX audio range",
              tr("全部")=="All",tr("导出 GIF…")=="Export GIF…" else { fatalError("English parser diagnostics or GIF controls") }
        guard displayName("默认姿态",label:"默认姿态")=="Default pose",
              displayName("表情 · 正常",label:"表情")=="Expression · 正常",
              displayName("正常",label:nil)=="正常",
              displayName("图层 6",label:"图层")=="Layer 6",
              tr("编号 4 · SD9")=="ID 4 · SD9", tr("几何")=="Geometry",
              tr("已替换\n图片：24 × 24")=="Replaced\nImage: 24 × 24" else { fatalError("Mixed language in generated labels") }
        guard tr("动画：正常\r\n图像：完成\n  depth 3 [遮罩至 depth 5]")=="Animation: 正常\nImage: 完成\n  depth 3 [mask through depth 5]",
              tr("关键形 2 / 3")=="Keyform 2 / 3", tr("三角形 12")=="Triangle 12",
              tr("顶点 6")=="Vertex 6" else { fatalError("Inspection data or geometry localization") }
        let chart=BmsImportView.Chart(path:"demo.bms",file:"demo.bms",notes:10,slot:0,level:5,included:true,table_level:"",
                                     slots:[.init(id:0,name:"SP HYPER"),.init(id:1,name:"SP NORMAL"),.init(id:2,name:"SP ANOTHER")])
        var suggested=chart, edited=chart
        suggested.slot=1; edited.slot=2; edited.level=9; edited.included=false
        let merged=suggested.keepingEdits(edited,from:chart)
        guard merged.slot==2, merged.level==9, !merged.included, suggested.keepingEdits(chart,from:chart).slot==1,
              !tr("已跳过谱面 extra.bms：暂不支持带随机分支的 BMS 谱面").contains("谱面") else { fatalError("BMS refresh or localization") }
        let model=ViewerModel();defer { model.backend?.stop() }
        guard exportName("日本語",fallback:"song_1",replaced:true)=="song_1_replaced",exportName("title_replaced",replaced:true)=="title_replaced" else { fatalError("English replacement/export names") }
        let game=URL(fileURLWithPath:ProcessInfo.processInfo.environment["IIDX_GAME_ROOT"]!)
        await model.scan(game.appendingPathComponent("33_Sparkle_Shower").path);await model.library.waitForResults()
        guard model.files.count>10000 else { fatalError("Folder loading failed: \(model.status)") }
        let invalid=FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString+".2dx")
        try Data(count:96).write(to:invalid);defer { try? FileManager.default.removeItem(at:invalid) }
        await model.open(invalid.path)
        guard tr(model.status)=="Unsupported 2DX format or encryption" else { fatalError("Backend error still untranslated: \(model.status)") }
        let file=game.appendingPathComponent("20_tricoro/data/graphic/test_effect_anime.ifs")
        await model.open(file.path);await model.selectItem()
        let originalName=model.title
        guard model.image != nil else { fatalError("Native preview failed") }
        let out=URL(fileURLWithPath:ProcessInfo.processInfo.environment["IIDX_LOCALIZATION_OUTPUT"]!)
        var frames:[String:CGRect]=[:]
        let view=ViewerWindow(model:model,startAutomatically:false,layoutObserver:{frames=$0})
        let host=NSHostingView(rootView:view.background(Color(nsColor:.windowBackgroundColor)))
        let window=NSWindow(contentRect:NSRect(x:0,y:0,width:1460,height:920),styleMask:[.titled,.resizable],backing:.buffered,defer:false)
        window.isReleasedWhenClosed=false;window.contentView=host;window.orderBack(nil)
        defer { window.close() }
        func capture(_ filename:String) throws {
            guard let image=host.bitmapImageRepForCachingDisplay(in:host.bounds) else { fatalError("Could not capture the application") }
            host.cacheDisplay(in:host.bounds,to:image)
            try image.representation(using:.png,properties:[:])!.write(to:out.appendingPathComponent(filename+".png"))
        }
        for code in ["en","zh-Hans"] {
            language.code=code
            for _ in 0..<15 { host.layoutSubtreeIfNeeded();window.displayIfNeeded();try await Task.sleep(for:.milliseconds(25)) }
            guard model.title==originalName,let playback=frames["playback"],let status=frames["status"],playback.maxY<=status.minY+1 else { fatalError("Language switch changed selection or obscured playback") }
            try capture("interface-"+code)
        }
        await model.open(game.appendingPathComponent("20_tricoro/data/sound/20032/20032.2dx").path)
        for _ in 0..<100 { if !model.working { break };try await Task.sleep(for:.milliseconds(25)) }
        model.selectedItem="song";await model.selectItem();language.code="en"
        guard model.displayTitle=="Full song preview",model.title=="完整乐曲预览" else { fatalError("Full song preview heading localization") }
        for _ in 0..<60 { host.layoutSubtreeIfNeeded();window.displayIfNeeded();try await Task.sleep(for:.milliseconds(50)) }
        try capture("interface-song-en")
        language.code="zh-Hans"
        guard model.displayTitle=="完整乐曲预览",model.selectedItem=="song" else { fatalError("Song title switch changed selection") }
        guard tr("资源库")=="资源库" else { fatalError("Chinese restore") }
        print("PASS Chinese/English interface, interpolation, native folder load, preview and playback layout")
    }
}

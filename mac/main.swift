// Kasane: pbranch の Mac アプリ。
//
// PPTX(または .pbranch プロジェクト)を開くと、裏で `pbranch open <ファイル> --no-browser` を起動し、
// その GUI をアプリのウィンドウ(WKWebView)で表示する。ウィンドウを閉じるとサーバも止める。
// 開き方: Finder の「このアプリで開く」、アイコンへのドラッグ&ドロップ、単体で起動してファイルを選ぶ。

import Cocoa
import UniformTypeIdentifiers
import WebKit

// MARK: - pbranch の起動方法

/// 同梱の Python(Contents/Resources/python)があればそれで `python -m pbranch` を動かす(全部入りのアプリ)。
/// 無ければ(開発用ビルド) インストール済みの pbranch コマンドを使う。
func pbranchCommand() -> (exe: String, args: [String])? {
    if let res = Bundle.main.resourcePath {
        let py = res + "/python/bin/python3"
        if FileManager.default.isExecutableFile(atPath: py) {
            return (py, ["-I", "-B", "-u", "-m", "pbranch"])  // -I は環境変数を見ないので -B(.pyc を書かない) -u(出力を溜めない) を直接渡す
        }
    }
    var candidates: [String] = []
    if let fromPlist = Bundle.main.object(forInfoDictionaryKey: "PBranchCLI") as? String, !fromPlist.isEmpty {
        candidates.append(fromPlist)
    }
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    candidates += ["\(home)/.local/bin/pbranch", "/opt/homebrew/bin/pbranch", "/usr/local/bin/pbranch"]
    return candidates.first { FileManager.default.isExecutableFile(atPath: $0) }.map { ($0, []) }
}

/// 開いたファイルに対応するプロジェクトのパス(pbranch open と同じ決め方: 発表.pptx → 発表.pbranch)
func projectPath(for url: URL) -> String {
    var isDir: ObjCBool = false
    if FileManager.default.fileExists(atPath: url.path, isDirectory: &isDir), isDir.boolValue {
        return url.standardizedFileURL.path
    }
    return url.deletingPathExtension().appendingPathExtension("pbranch").standardizedFileURL.path
}

// MARK: - プロジェクトごとのウィンドウ

final class ProjectWindow: NSObject, NSWindowDelegate, WKUIDelegate, WKNavigationDelegate, WKDownloadDelegate {
    let project: String
    let window: NSWindow
    let webView: WKWebView
    let process = Process()
    private var output = ""
    private var loaded = false
    var onClose: (() -> Void)?

    init(file: URL) {
        project = projectPath(for: file)
        let config = WKWebViewConfiguration()
        config.preferences.isElementFullscreenEnabled = true
        webView = WKWebView(frame: .zero, configuration: config)
        window = NSWindow(
            contentRect: NSRect(x: 0, y: 0, width: 1440, height: 900),
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered, defer: false)
        super.init()
        window.title = (project as NSString).lastPathComponent.replacingOccurrences(of: ".pbranch", with: "")
        window.subtitle = "起動中…"
        window.contentView = webView
        window.delegate = self
        window.isReleasedWhenClosed = false
        window.setFrameAutosaveName("KasaneProjectWindow")
        window.center()
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.loadHTMLString(Self.loadingPage, baseURL: nil)
        window.makeKeyAndOrderFront(nil)
        start(file: file)
    }

    static let loadingPage = """
    <html><body style="font:14px -apple-system;color:#6b7280;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;background:#f7f7f8">
    資料を読み込んでいます…</body></html>
    """

    private func start(file: URL) {
        guard let cmd = pbranchCommand() else {
            fail("pbranch コマンドが見つかりません。kasane のフォルダで `uv tool install -e .` を実行してください。")
            return
        }
        process.executableURL = URL(fileURLWithPath: cmd.exe)
        process.arguments = cmd.args + ["open", file.path, "--no-browser"]
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONDONTWRITEBYTECODE"] = "1"  // アプリの中に .pyc を書かない(署名が崩れる)
        for k in ["PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"] { env.removeValue(forKey: k) }
        env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:" + (env["PATH"] ?? "")
        process.environment = env
        let pipe = Pipe()
        process.standardOutput = pipe
        process.standardError = pipe
        pipe.fileHandleForReading.readabilityHandler = { [weak self] h in
            let data = h.availableData
            guard !data.isEmpty, let text = String(data: data, encoding: .utf8) else { return }
            DispatchQueue.main.async { self?.received(text) }
        }
        process.terminationHandler = { [weak self] p in
            DispatchQueue.main.async {
                guard let self else { return }
                if !self.loaded {
                    self.fail("起動できませんでした（終了コード \(p.terminationStatus)）\n\n" + self.output)
                } else if self.window.isVisible {
                    self.window.subtitle = "サーバが停止しました"
                }
            }
        }
        do {
            try process.run()
        } catch {
            fail("起動できませんでした: \(error.localizedDescription)")
        }
    }

    private func received(_ text: String) {
        output += text
        guard !loaded, let range = output.range(of: #"http://127\.0\.0\.1:\d+"#, options: .regularExpression),
              let url = URL(string: String(output[range])) else { return }
        loaded = true
        window.subtitle = ""
        // サーバが受け付け始めるまで少し待ってから読み込む
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.4) { self.webView.load(URLRequest(url: url)) }
    }

    private func fail(_ message: String) {
        window.subtitle = "エラー"
        let alert = NSAlert()
        alert.messageText = "資料を開けませんでした"
        alert.informativeText = String(message.suffix(1500))
        alert.alertStyle = .warning
        alert.beginSheetModal(for: window) { _ in self.window.close() }
    }

    func stop() {
        if process.isRunning { process.terminate() }
    }

    func windowWillClose(_ notification: Notification) {
        stop()
        onClose?()
    }

    // MARK: JavaScript のダイアログ(prompt / confirm / alert)を Mac のダイアログで出す

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let a = NSAlert()
        a.messageText = message
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "キャンセル")
        a.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn) }
    }

    func webView(_ webView: WKWebView, runJavaScriptTextInputPanelWithPrompt prompt: String, defaultText: String?,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (String?) -> Void) {
        let a = NSAlert()
        a.messageText = prompt
        let field = NSTextField(frame: NSRect(x: 0, y: 0, width: 320, height: 24))
        field.stringValue = defaultText ?? ""
        a.accessoryView = field
        a.addButton(withTitle: "OK")
        a.addButton(withTitle: "キャンセル")
        a.window.initialFirstResponder = field
        a.beginSheetModal(for: window) { completionHandler($0 == .alertFirstButtonReturn ? field.stringValue : nil) }
    }

    // ファイルの選択(Baseの読み戻しなど)
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = parameters.allowsDirectories
        if let pptx = UTType("org.openxmlformats.presentationml.presentation") {
            panel.allowedContentTypes = [pptx]
        }
        panel.beginSheetModal(for: window) { completionHandler($0 == .OK ? panel.urls : nil) }
    }

    // target="_blank" などの外部リンクはブラウザで開く
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration,
                 for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url { NSWorkspace.shared.open(url) }
        return nil
    }

    // MARK: ダウンロード(書き出したPPTX・PDF)は「ダウンロード」フォルダへ

    func webView(_ webView: WKWebView, decidePolicyFor navigationAction: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        decisionHandler(navigationAction.shouldPerformDownload ? .download : .allow)
    }

    func webView(_ webView: WKWebView, decidePolicyFor navigationResponse: WKNavigationResponse,
                 decisionHandler: @escaping (WKNavigationResponsePolicy) -> Void) {
        decisionHandler(navigationResponse.canShowMIMEType ? .allow : .download)
    }

    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        download.delegate = self
    }

    func webView(_ webView: WKWebView, navigationResponse: WKNavigationResponse, didBecome download: WKDownload) {
        download.delegate = self
    }

    private var downloads: [ObjectIdentifier: URL] = [:]

    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let dir = FileManager.default.urls(for: .downloadsDirectory, in: .userDomainMask)[0]
        var dest = dir.appendingPathComponent(suggestedFilename)
        let base = dest.deletingPathExtension().lastPathComponent, ext = dest.pathExtension
        var n = 2
        while FileManager.default.fileExists(atPath: dest.path) {
            dest = dir.appendingPathComponent("\(base) \(n)").appendingPathExtension(ext)
            n += 1
        }
        downloads[ObjectIdentifier(download)] = dest
        completionHandler(dest)
    }

    func downloadDidFinish(_ download: WKDownload) {
        if let dest = downloads.removeValue(forKey: ObjectIdentifier(download)) {
            NSWorkspace.shared.activateFileViewerSelecting([dest])
        }
    }
}

// MARK: - アプリ

final class AppDelegate: NSObject, NSApplicationDelegate {
    var windows: [String: ProjectWindow] = [:]
    private var openedSomething = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        buildMenu()
        // ファイルを渡されずに起動したら、開くファイルを選んでもらう
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.5) {
            if !self.openedSomething { self.openDocument(nil) }
        }
    }

    func application(_ application: NSApplication, open urls: [URL]) {
        openedSomething = true
        urls.forEach(open)
    }

    func open(_ url: URL) {
        let key = projectPath(for: url)
        if let existing = windows[key] {  // 同じプロジェクトは2重に起動しない
            existing.window.makeKeyAndOrderFront(nil)
            return
        }
        let w = ProjectWindow(file: url)
        w.onClose = { [weak self] in self?.windows.removeValue(forKey: key) }
        windows[key] = w
        NSDocumentController.shared.noteNewRecentDocumentURL(url)
    }

    @objc func openDocument(_ sender: Any?) {
        let panel = NSOpenPanel()
        panel.message = "管理するPowerPoint資料（.pptx）か、プロジェクト（.pbranch）を選んでください"
        panel.canChooseDirectories = true
        panel.allowsMultipleSelection = true
        if let pptx = UTType("org.openxmlformats.presentationml.presentation") {
            panel.allowedContentTypes = [pptx, .folder]
        }
        openedSomething = true
        if panel.runModal() == .OK {
            panel.urls.forEach(open)
        } else if windows.isEmpty {
            NSApp.terminate(nil)
        }
    }

    @objc func reload(_ sender: Any?) {
        (NSApp.keyWindow?.contentView as? WKWebView)?.reload()
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationWillTerminate(_ notification: Notification) {
        windows.values.forEach { $0.stop() }
    }

    private func buildMenu() {
        let main = NSMenu()
        let appName = ProcessInfo.processInfo.processName

        let appItem = NSMenuItem()
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "\(appName)について", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: "")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "\(appName)を隠す", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(.separator())
        appMenu.addItem(withTitle: "\(appName)を終了", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu
        main.addItem(appItem)

        let fileItem = NSMenuItem()
        let fileMenu = NSMenu(title: "ファイル")
        fileMenu.addItem(withTitle: "開く…", action: #selector(openDocument(_:)), keyEquivalent: "o")
        fileMenu.addItem(withTitle: "閉じる", action: #selector(NSWindow.performClose(_:)), keyEquivalent: "w")
        fileItem.submenu = fileMenu
        main.addItem(fileItem)

        // テキスト欄でコピー&ペーストを使うために必要
        let editItem = NSMenuItem()
        let editMenu = NSMenu(title: "編集")
        editMenu.addItem(withTitle: "取り消す", action: Selector(("undo:")), keyEquivalent: "z")
        editMenu.addItem(withTitle: "やり直す", action: Selector(("redo:")), keyEquivalent: "Z")
        editMenu.addItem(.separator())
        editMenu.addItem(withTitle: "カット", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "コピー", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "ペースト", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "すべてを選択", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        editItem.submenu = editMenu
        main.addItem(editItem)

        let viewItem = NSMenuItem()
        let viewMenu = NSMenu(title: "表示")
        viewMenu.addItem(withTitle: "再読み込み", action: #selector(reload(_:)), keyEquivalent: "r")
        viewMenu.addItem(withTitle: "フルスクリーン", action: #selector(NSWindow.toggleFullScreen(_:)), keyEquivalent: "f")
        viewItem.submenu = viewMenu
        main.addItem(viewItem)

        let windowItem = NSMenuItem()
        let windowMenu = NSMenu(title: "ウインドウ")
        windowMenu.addItem(withTitle: "しまう", action: #selector(NSWindow.performMiniaturize(_:)), keyEquivalent: "m")
        windowItem.submenu = windowMenu
        main.addItem(windowItem)
        NSApp.windowsMenu = windowMenu

        NSApp.mainMenu = main
    }
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()

import Cocoa
import WebKit

final class Studio: NSObject, NSApplicationDelegate, NSWindowDelegate, WKNavigationDelegate, WKUIDelegate, WKDownloadDelegate {
    let process = Process()
    let command = Pipe()
    let output = Pipe()
    static let support = FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
    static let current = support.appendingPathComponent("openDEO", isDirectory: true)
    static let previous: URL = {
        guard let file = Bundle.main.url(forResource: "previous-library", withExtension: "txt"),
              let raw = try? String(contentsOf: file, encoding: .ascii) else { return current }
        let name = raw.trimmingCharacters(in: .whitespacesAndNewlines)
        guard name.range(of: "^[A-Za-z0-9]+$", options: .regularExpression) != nil else { return current }
        return support.appendingPathComponent(name, isDirectory: true)
    }()
    static func hasData(_ url: URL) -> Bool {
        ["projects", ".env"].contains { FileManager.default.fileExists(atPath: url.appendingPathComponent($0).path) }
    }
    // Each project contains absolute source paths. Reuse old libraries in place.
    let base: URL = {
        return !Studio.hasData(Studio.current) && Studio.hasData(Studio.previous) ? Studio.previous : Studio.current
    }()
    var window: NSWindow!
    var web: WKWebView!
    var address: URL?
    var ownsService = false
    var closing = false
    var transfers = Set<WKDownload>()

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.appearance = NSAppearance(named: .aqua)
        let main = NSMenu()
        let app = NSMenu(title: "openDEO")
        app.addItem(withTitle: "打开网页版", action: #selector(browser), keyEquivalent: "b").target = self
        app.addItem(withTitle: "项目目录", action: #selector(folder), keyEquivalent: "p").target = self
        if base != Self.previous && Self.hasData(Self.previous) {
            app.addItem(withTitle: "旧版项目目录", action: #selector(oldFolder), keyEquivalent: "").target = self
        }
        app.addItem(.separator())
        app.addItem(withTitle: "退出 openDEO", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        let edit = NSMenu(title: "编辑")
        for (title, action, key) in [("撤销", "undo:", "z"), ("重做", "redo:", "Z"), ("剪切", "cut:", "x"),
                                     ("复制", "copy:", "c"), ("粘贴", "paste:", "v"), ("全选", "selectAll:", "a")] {
            edit.addItem(withTitle: title, action: Selector(action), keyEquivalent: key)
        }
        for menu in [app, edit] {
            let item = NSMenuItem()
            item.submenu = menu
            main.addItem(item)
        }
        NSApp.mainMenu = main
        let visible = (NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1240, height: 840))
        let area = NSRect(x: 0, y: 0, width: min(1340, visible.width * 0.94), height: min(940, visible.height * 0.88))
        window = NSWindow(contentRect: area, styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false)
        window.title = "openDEO   ·   正在启动"
        window.minSize = NSSize(width: 700, height: 490)
        window.isReleasedWhenClosed = false
        window.delegate = self
        let accessory = NSTitlebarAccessoryViewController()
        let buttons = NSStackView(views: [
            NSButton(title: "项目目录", target: self, action: #selector(folder)),
            NSButton(title: "打开网页版 ↗", target: self, action: #selector(browser))])
        buttons.orientation = .horizontal
        buttons.edgeInsets = NSEdgeInsets(top: 0, left: 6, bottom: 0, right: 10)
        buttons.setFrameSize(buttons.fittingSize)
        accessory.view = buttons
        accessory.layoutAttribute = .right
        window.addTitlebarAccessoryViewController(accessory)
        let config = WKWebViewConfiguration()
        web = WKWebView(frame: area, configuration: config)
        web.navigationDelegate = self
        web.uiDelegate = self
        web.underPageBackgroundColor = NSColor(calibratedWhite: 0.98, alpha: 1)
        window.contentView = web
        window.center()
        window.makeKeyAndOrderFront(nil)
        NSApp.activate(ignoringOtherApps: true)
        do { try start() } catch { failure(error.localizedDescription) }
    }

    func start() throws {
        let resources = Bundle.main.resourceURL!
        try FileManager.default.createDirectory(at: base, withIntermediateDirectories: true)
        var env = ProcessInfo.processInfo.environment
        env["PYTHONHOME"] = nil
        env["PYTHONPATH"] = resources.appendingPathComponent("packages").path
        for flag in ["PYTHONNOUSERSITE", "PYTHONDONTWRITEBYTECODE", "PYTHONUTF8", "PYTHONSAFEPATH"] {
            env[flag] = "1"
        }
        env["PATH"] = resources.appendingPathComponent("tools").path + ":" + (env["PATH"] ?? "/usr/bin:/bin")
        let certificates = resources.appendingPathComponent("runtime/cacert.pem")
        if FileManager.default.fileExists(atPath: certificates.path) { env["SSL_CERT_FILE"] = certificates.path }
        process.executableURL = resources.appendingPathComponent("runtime/bin/python3")
        process.arguments = ["-u", "-m", "va.studio.desktop"]
        process.environment = env
        process.currentDirectoryURL = base
        process.standardInput = command
        process.standardOutput = output
        let log = base.appendingPathComponent("startup.log")
        FileManager.default.createFile(atPath: log.path, contents: nil)
        process.standardError = try FileHandle(forWritingTo: log)
        try process.run()
        DispatchQueue.global().async {
            var data = Data()
            while !data.contains(10) && data.count < 512 {
                let chunk = self.output.fileHandleForReading.availableData
                if chunk.isEmpty { break }
                data.append(chunk)
            }
            let line = String(decoding: data.prefix(512), as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
            DispatchQueue.main.async { self.connect(line) }
        }
    }

    func connect(_ line: String) {
        if closing { return }
        guard line.range(of: #"^(READY|REUSE) http://127\.0\.0\.1:[0-9]{1,5}/$"#, options: .regularExpression) != nil,
              let value = line.split(separator: " ").last, let url = URL(string: String(value)) else {
            failure("请检查应用是否完整。启动日志位于 \(base.appendingPathComponent("startup.log").path)")
            return
        }
        ownsService = line.hasPrefix("READY ")
        address = url
        window.title = "openDEO   ·   剪辑工作台"
        web.load(URLRequest(url: url))
        if ownsService {
            process.terminationHandler = { _ in DispatchQueue.main.async {
                if !self.closing { self.failure("本机服务已停止。请重新打开 openDEO。") }
            }}
        }
    }

    func failure(_ info: String) {
        let alert = NSAlert()
        alert.messageText = "工作台无法运行"
        alert.informativeText = info
        alert.addButton(withTitle: "关闭")
        alert.runModal()
        NSApp.terminate(nil)
    }

    @objc func browser() { if let url = address { NSWorkspace.shared.open(url) } }
    @objc func folder() {
        guard let address, !closing else { return }
        // Use the service's current selection even when a browser tab changed it.
        var request = URLRequest(url: address.appendingPathComponent("api/storage/open"), timeoutInterval: 15)
        request.httpMethod = "POST"
        request.setValue("1", forHTTPHeaderField: "X-openDEO")
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.httpBody = Data("{}".utf8)
        URLSession.shared.dataTask(with: request) { _, response, _ in
            guard (response as? HTTPURLResponse)?.statusCode != 200 else { return }
            DispatchQueue.main.async {
                guard !self.closing else { return }
                let alert = NSAlert()
                alert.messageText = "无法打开项目目录"
                alert.informativeText = "请检查硬盘连接，或在设置中重新选择保存位置。"
                alert.beginSheetModal(for: self.window)
            }
        }.resume()
    }
    @objc func oldFolder() { NSWorkspace.shared.open(Self.previous) }

    func windowShouldClose(_ sender: NSWindow) -> Bool {
        NSApp.terminate(nil)
        return false
    }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if closing { return .terminateLater }
        if !transfers.isEmpty {
            let alert = NSAlert()
            alert.messageText = "正在保存文件，请完成后再退出。"
            alert.runModal()
            return .terminateCancel
        }
        closing = true
        guard process.isRunning else { return .terminateNow }
        window.title = "openDEO   ·   正在等待任务完成"
        try? command.fileHandleForWriting.close()
        DispatchQueue.global().async {
            self.process.waitUntilExit()
            DispatchQueue.main.async { sender.reply(toApplicationShouldTerminate: true) }
        }
        return .terminateLater
    }
    func webView(_ webView: WKWebView, runOpenPanelWith parameters: WKOpenPanelParameters,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping ([URL]?) -> Void) {
        let panel = NSOpenPanel()
        panel.allowsMultipleSelection = parameters.allowsMultipleSelection
        panel.canChooseDirectories = false
        panel.beginSheetModal(for: window) { r in completionHandler(r == .OK ? panel.urls : nil) }
    }
    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String,
                 initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let panel = NSAlert()
        panel.messageText = message
        panel.addButton(withTitle: "继续")
        panel.addButton(withTitle: "取消")
        panel.beginSheetModal(for: window) { r in completionHandler(r == .alertFirstButtonReturn) }
    }
    func webView(_ webView: WKWebView, decidePolicyFor action: WKNavigationAction,
                 decisionHandler: @escaping (WKNavigationActionPolicy) -> Void) {
        guard let url = action.request.url, let root = address?.absoluteString else { decisionHandler(.cancel); return }
        if action.shouldPerformDownload && (url.absoluteString.hasPrefix(root) || url.scheme == "blob") {
            decisionHandler(.download)
        } else if url.absoluteString.hasPrefix(root) && action.targetFrame == nil {
            NSWorkspace.shared.open(url)
            decisionHandler(.cancel)
        } else {
            decisionHandler(url.absoluteString.hasPrefix(root) || url.absoluteString == "about:blank" ? .allow : .cancel)
        }
    }
    func webView(_ webView: WKWebView, navigationAction: WKNavigationAction, didBecome download: WKDownload) {
        transfers.insert(download)
        download.delegate = self
    }
    func download(_ download: WKDownload, decideDestinationUsing response: URLResponse, suggestedFilename: String,
                  completionHandler: @escaping (URL?) -> Void) {
        let panel = NSSavePanel()
        panel.nameFieldStringValue = suggestedFilename
        panel.beginSheetModal(for: window) { result in
            if result != .OK { self.transfers.remove(download) }
            completionHandler(result == .OK ? panel.url : nil)
        }
    }
    func downloadDidFinish(_ download: WKDownload) { transfers.remove(download) }
    func download(_ download: WKDownload, didFailWithError error: Error, resumeData: Data?) {
        if transfers.remove(download) != nil { NSAlert(error: error).beginSheetModal(for: window) }
    }
}
let application = NSApplication.shared
let delegate = Studio()
application.delegate = delegate
application.setActivationPolicy(.regular)
application.run()

// 宅訳.app
// 文書（PDF・テキスト）を、翻訳（PLaMo）→点検（逆翻訳照合）→LLM判定の順に
// 対話的に処理する小さなアプリケーション。
// 実体は ~/pdf-translate/pipeline.py で、このアプリは画面と入出力だけを持つ。

import Cocoa

final class DropView: NSView {
var onDropPDF: ((String) -> Void)?

override init(frame: NSRect) {
super.init(frame: frame)
registerForDraggedTypes([.fileURL])
}
required init?(coder: NSCoder) { fatalError("init(coder:) has not been implemented")}

override func draggingEntered(_ sender: NSDraggingInfo) -> NSDragOperation {
return.copy
}
override func performDragOperation(_ sender: NSDraggingInfo) -> Bool {
guard let urls = sender.draggingPasteboard.readObjects(
forClasses: [NSURL.self],
options: [.urlReadingFileURLsOnly: true]) as? [URL],
let pdf = urls.first(where: { ["pdf", "txt", "md", "markdown"].contains($0.pathExtension.lowercased())})
else { return false}
onDropPDF?(pdf.path)
return true
}
}

final class AppDelegate: NSObject, NSApplicationDelegate, NSMenuDelegate {
var window: NSWindow!
var pathField: NSTextField!
var judgeEnabled = UserDefaults.standard.bool(forKey: "judgeEnabled")
var judgeMenuItem: NSMenuItem!
var translateModel = UserDefaults.standard.string(forKey: "translateModel") ?? "plamo-3-translate-8b"
var judgeModel = UserDefaults.standard.string(forKey: "judgeModel") ?? "openai/gpt-oss-20b"
var translateModelMenu: NSMenu!
var judgeModelMenu: NSMenu!
var settingsMenu: NSMenu!
var translateModelItem: NSMenuItem!
var judgeModelItem: NSMenuItem!
var sourceLang = UserDefaults.standard.string(forKey: "sourceLang") ?? "en"
var targetLang = UserDefaults.standard.string(forKey: "targetLang") ?? "ja"
var sourceLangMenu: NSMenu!
var targetLangMenu: NSMenu!
var sourceLangItem: NSMenuItem!
var targetLangItem: NSMenuItem!
let languages: [(code: String, name: String)] = [
("en", "英語"), ("ja", "日本語"), ("zh", "中国語"), ("ko", "韓国語"),
("de", "ドイツ語"), ("fr", "フランス語"), ("es", "スペイン語"),
]
var glossaryCheck: NSButton!
var stylePopup: NSPopUpButton!
var languageLabel: NSTextField!
var statusLabel: NSTextField!
var logView: NSTextView!
var runButton: NSButton!
var stopButton: NSButton!
var continueButton: NSButton!
var openButton: NSButton!
var stageLabel: NSTextField!
var progressBar: NSProgressIndicator!
var switchButton: NSButton!
var guideLabel: NSTextField!
var chooseButton: NSButton!
var pasteButton: NSButton!
var copyResultButton: NSButton!
var outputField: NSTextField!
var outputBase: String = UserDefaults.standard.string(forKey: "outputBase") ?? ""
var currentOutputDir: String = ""
var loadButton: NSButton!
var plamoLoaded = false
var judgeLoaded = false
var waitingSwitch = false
var finishedOK = false
var autoSwitching = false
var judgeFailed = false
var loadingPlamo = false
var loadCancelled = false
var setupButton: NSButton!
var setupNeeded = false
var settingUp = false
var pendingPDF: String?

var process: Process?
var stdinPipe: Pipe?
var pdfPath: String = ""

var updateCheckMenuItem: NSMenuItem!
let home = FileManager.default.homeDirectoryForCurrentUser.path
var pythonPath: String { home + "/venvs/pdf-translate/bin/python"}
var pipelinePath: String { home + "/pdf-translate/pipeline.py"}
var glossaryPath: String { home + "/pdf-translate/glossary.tsv"}


// MARK: - 更新チェック
// GitHub Releases の最新版を問い合わせ、新しい版があるときだけ知らせる。
// 自動では置き換えない。送るのは版の問い合わせだけで、文書は送らない。
var appVersion: String {
Bundle.main.infoDictionary?["CFBundleShortVersionString"] as? String ?? "0.0.0"
}
var updateCheckEnabled: Bool {
UserDefaults.standard.object(forKey: "checkUpdatesAtLaunch") as? Bool ?? true
}
func versionParts(_ version: String) -> [Int] {
version.trimmingCharacters(in: CharacterSet(charactersIn: "vV "))
.split(separator: ".")
.map { Int($0.prefix(while: { $0.isNumber })) ?? 0 }
}
func isNewerVersion(_ candidate: String, than current: String) -> Bool {
let a = versionParts(candidate), b = versionParts(current)
for i in 0..<max(a.count, b.count) {
let x = i < a.count ? a[i] : 0
let y = i < b.count ? b[i] : 0
if x != y { return x > y }
}
return false
}
@objc func toggleUpdateCheck() {
let enabled = !updateCheckEnabled
UserDefaults.standard.set(enabled, forKey: "checkUpdatesAtLaunch")
updateCheckMenuItem.state = enabled ? .on : .off
}
@objc func checkForUpdatesMenu() {
checkForUpdates(manual: true)
}
func checkForUpdates(manual: Bool) {
let api = URL(string: "https://api.github.com/repos/ihsorihemuk52967828/taku-yaku/releases/latest")!
var request = URLRequest(url: api)
request.timeoutInterval = 10
request.setValue("application/vnd.github+json", forHTTPHeaderField: "Accept")
request.setValue("TakuYaku/\(appVersion)", forHTTPHeaderField: "User-Agent")
URLSession.shared.dataTask(with: request) { [weak self] data, response, _ in
var latest: String? = nil
var page = URL(string: "https://github.com/ihsorihemuk52967828/taku-yaku/releases")!
if let data = data,
(response as? HTTPURLResponse)?.statusCode == 200,
let object = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
let tag = object["tag_name"] as? String {
latest = tag.trimmingCharacters(in: CharacterSet(charactersIn: "vV"))
if let urlText = object["html_url"] as? String, let url = URL(string: urlText) {
page = url
}
}
DispatchQueue.main.async {
guard let self = self else { return }
guard let latest = latest else {
if manual {
self.showUpdateMessage("新しい版を確認できませんでした",
"インターネットに接続できないか、配布ページに届きませんでした。作業はそのまま続けられます。")
}
return
}
if self.isNewerVersion(latest, than: self.appVersion) {
let skipped = UserDefaults.standard.string(forKey: "skippedUpdateVersion")
if manual || skipped != latest {
self.showUpdateAvailable(latest: latest, page: page)
}
} else if manual {
self.showUpdateMessage("新しい版はありません",
"現在の版（\(self.appVersion)）が最新です。")
}
}
}.resume()
}
func showUpdateAvailable(latest: String, page: URL) {
let alert = NSAlert()
alert.messageText = "宅訳の新しい版 \(latest) があります"
alert.informativeText = "現在の版は \(appVersion) です。配布ページから新しい版をダウンロードして、Applicationsフォルダの「宅訳.app」と置き換えてください。自動では置き換えません。"
alert.addButton(withTitle: "配布ページを開く")
alert.addButton(withTitle: "あとで")
alert.addButton(withTitle: "この版は知らせない")
switch alert.runModal() {
case .alertFirstButtonReturn:
NSWorkspace.shared.open(page)
case .alertThirdButtonReturn:
UserDefaults.standard.set(latest, forKey: "skippedUpdateVersion")
default:
break
}
}
func showUpdateMessage(_ message: String, _ informative: String) {
let alert = NSAlert()
alert.messageText = message
alert.informativeText = informative
alert.addButton(withTitle: "OK")
alert.runModal()
}

func buildMenu() {
let mainMenu = NSMenu()
// アプリメニュー（メニューバーの「宅訳」）
let appItem = NSMenuItem()
mainMenu.addItem(appItem)
let appMenu = NSMenu(title: "宅訳")
appItem.submenu = appMenu
appMenu.addItem(NSMenuItem(title: "宅訳について", action: #selector(NSApplication.orderFrontStandardAboutPanel(_:)), keyEquivalent: ""))
appMenu.addItem(NSMenuItem.separator())
appMenu.addItem(NSMenuItem(title: "宅訳を隠す", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h"))
appMenu.addItem(NSMenuItem.separator())
appMenu.addItem(NSMenuItem(title: "宅訳を終了", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q"))
// 編集メニュー（記録のコピー用）
let editItem = NSMenuItem()
mainMenu.addItem(editItem)
let editMenu = NSMenu(title: "編集")
editItem.submenu = editMenu
editMenu.addItem(NSMenuItem(title: "取り消す", action: Selector(("undo:")), keyEquivalent: "z"))
editMenu.addItem(NSMenuItem(title: "やり直す", action: Selector(("redo:")), keyEquivalent: "Z"))
editMenu.addItem(NSMenuItem.separator())
editMenu.addItem(NSMenuItem(title: "カット", action: #selector(NSText.cut(_:)), keyEquivalent: "x"))
editMenu.addItem(NSMenuItem(title: "コピー", action: #selector(NSText.copy(_:)), keyEquivalent: "c"))
editMenu.addItem(NSMenuItem(title: "ペースト", action: #selector(NSText.paste(_:)), keyEquivalent: "v"))
editMenu.addItem(NSMenuItem(title: "すべてを選択", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a"))
editMenu.addItem(NSMenuItem.separator())
editMenu.addItem(NSMenuItem(title: "記録をすべてコピー", action: #selector(copyLog), keyEquivalent: ""))
let settingsItem = NSMenuItem()
mainMenu.addItem(settingsItem)
settingsMenu = NSMenu(title: "設定")
settingsMenu.delegate = self
settingsItem.submenu = settingsMenu
judgeMenuItem = NSMenuItem(title: "LLM判定を行う", action: #selector(toggleJudge), keyEquivalent: "")
judgeMenuItem.state = judgeEnabled ? NSControl.StateValue.on : NSControl.StateValue.off
settingsMenu.addItem(judgeMenuItem)
settingsMenu.addItem(NSMenuItem(title: "初回セットアップを再実行", action: #selector(runSetup), keyEquivalent: ""))
settingsMenu.addItem(NSMenuItem.separator())
updateCheckMenuItem = NSMenuItem(title: "起動時に新しい版を確認する", action: #selector(toggleUpdateCheck), keyEquivalent: "")
updateCheckMenuItem.state = updateCheckEnabled ? .on : .off
settingsMenu.addItem(updateCheckMenuItem)
settingsMenu.addItem(NSMenuItem(title: "新しい版を確認…", action: #selector(checkForUpdatesMenu), keyEquivalent: ""))
settingsMenu.addItem(NSMenuItem.separator())
let tmItem = NSMenuItem(title: "翻訳モデル", action: nil, keyEquivalent: "")
translateModelItem = tmItem
translateModelMenu = NSMenu(title: "翻訳モデル")
tmItem.submenu = translateModelMenu
settingsMenu.addItem(tmItem)
let jmItem = NSMenuItem(title: "判定モデル", action: nil, keyEquivalent: "")
judgeModelItem = jmItem
judgeModelMenu = NSMenu(title: "判定モデル")
jmItem.submenu = judgeModelMenu
settingsMenu.addItem(jmItem)
settingsMenu.addItem(NSMenuItem.separator())
let slItem = NSMenuItem(title: "原文の言語", action: nil, keyEquivalent: "")
sourceLangItem = slItem
sourceLangMenu = NSMenu(title: "原文の言語")
slItem.submenu = sourceLangMenu
settingsMenu.addItem(slItem)
let tlItem = NSMenuItem(title: "訳文の言語", action: nil, keyEquivalent: "")
targetLangItem = tlItem
targetLangMenu = NSMenu(title: "訳文の言語")
tlItem.submenu = targetLangMenu
settingsMenu.addItem(tlItem)
refreshLanguageMenus()
refreshModelMenus()
NSApp.mainMenu = mainMenu
}

func applicationDidFinishLaunching(_ notification: Notification) {
buildMenu()
buildWindow()
checkSetup()
refreshModelStatus()
if let pending = pendingPDF {
pendingPDF = nil
setPDF(pending)
}
Timer.scheduledTimer(withTimeInterval: 4, repeats: true) { [weak self] _ in
self?.refreshModelStatus()
}
if setupNeeded {
appendLog("初回セットアップが必要です。右上の「セットアップを開始」を押してください。翻訳モデル等、合計約6GBをダウンロードします。\n")
} else {
appendLog("文書（PDF・テキスト）を落とすか①で選ぶか、テキストを貼り付けて、③「翻訳を開始」を押してください。モデルの読み込みは自動です（②は予備です）。\n")
}
appendLog("LLM判定まで行う場合も、モデル切り替えは自動です。ターミナル操作は不要です。\n")
if updateCheckEnabled {
DispatchQueue.main.asyncAfter(deadline: .now() + 1.0) { [weak self] in
self?.checkForUpdates(manual: false)
}
}
}

func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
return true
}

// FinderでPDFをアプリへ落とした場合
func application(_ sender: NSApplication, openFile filename: String) -> Bool {
if pathField == nil {
pendingPDF = filename
} else {
setPDF(filename)
}
return true
}

func buildWindow() {
let rect = NSRect(x: 0, y: 0, width: 780, height: 760)
window = NSWindow(contentRect: rect,
styleMask: [.titled, .closable, .miniaturizable, .resizable],
backing: .buffered, defer: false)
window.title = "宅訳"
window.center()

let drop = DropView(frame: rect)
drop.autoresizingMask = [.width, .height]
drop.onDropPDF = { [weak self] path in self?.setPDF(path) }
window.contentView = drop

func label(_ text: String, _ frame: NSRect) -> NSTextField {
let field = NSTextField(labelWithString: text)
field.frame = frame
drop.addSubview(field)
return field
}
func button(_ title: String, _ frame: NSRect, _ action: Selector) -> NSButton {
let btn = NSButton(title: title, target: self, action: action)
btn.frame = frame
btn.bezelStyle = NSButton.BezelStyle.rounded
drop.addSubview(btn)
return btn
}

// 上から下へ、番号の順に進める配置
guideLabel = label("文書（PDF・テキスト）をこの画面へ落としてください。", NSRect(x: 20, y: 716, width: 480, height: 24))
guideLabel.font = NSFont.boldSystemFont(ofSize: 14)
setupButton = button("セットアップを開始", NSRect(x: 510, y: 712, width: 250, height: 32), #selector(runSetup))
setupButton.isHidden = true

chooseButton = button("① 文書を選ぶ", NSRect(x: 20, y: 676, width: 140, height: 32), #selector(choosePDF))
pathField = NSTextField(frame: NSRect(x: 170, y: 680, width: 380, height: 24))
pathField.placeholderString = "PDF・テキストを落としても指定できます"
pasteButton = button("① テキストを貼り付ける", NSRect(x: 560, y: 676, width: 200, height: 32), #selector(pasteText))
pathField.isEditable = false
drop.addSubview(pathField)

languageLabel = label("", NSRect(x: 180, y: 652, width: 580, height: 22))
languageLabel.font = NSFont.boldSystemFont(ofSize: 13)
glossaryCheck = NSButton(checkboxWithTitle: "訳語集を使う（~/pdf-translate/glossary.tsv）", target: nil, action: nil)
glossaryCheck.frame = NSRect(x: 180, y: 624, width: 520, height: 22)
glossaryCheck.state = FileManager.default.fileExists(atPath: glossaryPath) ? NSControl.StateValue.on : NSControl.StateValue.off
drop.addSubview(glossaryCheck)
_ = label("文体:", NSRect(x: 180, y: 596, width: 50, height: 22))
stylePopup = NSPopUpButton(frame: NSRect(x: 230, y: 594, width: 180, height: 26))
stylePopup.addItems(withTitles: ["である調", "です・ます調"])
drop.addSubview(stylePopup)

loadButton = button("② 翻訳モデルを読み込む", NSRect(x: 20, y: 548, width: 190, height: 32), #selector(loadPlamo))
statusLabel = label("モデル: 確認中…", NSRect(x: 220, y: 554, width: 420, height: 22))
statusLabel.lineBreakMode = NSLineBreakMode.byTruncatingTail
_ = button("状態を更新", NSRect(x: 645, y: 550, width: 115, height: 28), #selector(refreshModelStatus))

_ = button("出力先を選ぶ", NSRect(x: 20, y: 500, width: 140, height: 32), #selector(chooseOutputBase))
outputField = NSTextField(frame: NSRect(x: 170, y: 504, width: 420, height: 24))
outputField.isEditable = false
outputField.placeholderString = "未指定（入力と同じフォルダへ出力）"
outputField.stringValue = outputBase
drop.addSubview(outputField)
_ = button("既定に戻す", NSRect(x: 600, y: 500, width: 160, height: 32), #selector(clearOutputBase))

runButton = button("③ 翻訳を開始", NSRect(x: 20, y: 452, width: 190, height: 32), #selector(startPressed))
stopButton = button("中断", NSRect(x: 220, y: 452, width: 90, height: 32), #selector(stopPipeline))
stopButton.isEnabled = false
runButton.isEnabled = false
stageLabel = label("段階: 待機中", NSRect(x: 320, y: 458, width: 540, height: 24))
stageLabel.font = NSFont.boldSystemFont(ofSize: 15)
progressBar = NSProgressIndicator(frame: NSRect(x: 320, y: 438, width: 440, height: 14))
progressBar.isIndeterminate = false
progressBar.minValue = 0
progressBar.maxValue = 100
progressBar.doubleValue = 0
drop.addSubview(progressBar)

openButton = button("④ 出力フォルダを開く", NSRect(x: 20, y: 390, width: 230, height: 32), #selector(openOutputFolder))
openButton.isEnabled = false
_ = button("モデルを取り外す", NSRect(x: 260, y: 390, width: 170, height: 32), #selector(unloadModels))
copyResultButton = button("訳文をコピー", NSRect(x: 440, y: 390, width: 170, height: 32), #selector(copyResult))
copyResultButton.isEnabled = false
_ = label("判定・言語（設定メニュー）・訳語集・文体・出力先は、③「翻訳を開始」を押す前に選んでください。", NSRect(x: 20, y: 354, width: 740, height: 22))

_ = button("記録をすべてコピー", NSRect(x: 590, y: 318, width: 170, height: 28), #selector(copyLog))
let scroll = NSScrollView(frame: NSRect(x: 20, y: 20, width: 740, height: 292))
scroll.hasVerticalScroller = true
scroll.autoresizingMask = [.width, .height]
logView = NSTextView(frame: scroll.bounds)
logView.isEditable = false
logView.isSelectable = true
logView.font = NSFont.systemFont(ofSize: 13)
logView.textColor = NSColor.labelColor
logView.backgroundColor = NSColor.textBackgroundColor
logView.autoresizingMask = [.width, .height]
scroll.documentView = logView
drop.addSubview(scroll)

updateGuide()
window.makeKeyAndOrderFront(nil)
NSApp.activate(ignoringOtherApps: true)
}



// 今の状態から、次に押すボタンを1つだけ示す
func updateGuide() {
let buttons = [chooseButton, loadButton, runButton, switchButton, continueButton, openButton, setupButton]
for b in buttons { b?.keyEquivalent = "" }
guideLabel.textColor = NSColor.labelColor
guideLabel.font = NSFont.boldSystemFont(ofSize: 14)
func mark(_ b: NSButton?, _ text: String) {
guideLabel.stringValue = text
b?.keyEquivalent = "\r"
}
let sameLanguage = sourceLang == targetLang
let sourceName = languages.first(where: { $0.code == sourceLang })?.name ?? sourceLang
let targetName = languages.first(where: { $0.code == targetLang })?.name ?? targetLang
languageLabel?.stringValue = "言語: \(sourceName) → \(targetName)（設定メニューで変更）"
+ ((sourceLang == "en" && targetLang == "ja") ? "" : "　訳語集は英→日のときだけ使います")
runButton.isEnabled = process == nil && loadingPlamo == false && settingUp == false && setupNeeded == false && pdfPath.isEmpty == false && sameLanguage == false
let busy = process != nil || loadingPlamo || settingUp
stopButton.isEnabled = busy
chooseButton.isEnabled = busy == false && setupNeeded == false
pasteButton?.isEnabled = busy == false && setupNeeded == false
copyResultButton?.isEnabled = busy == false && finishedOK
loadButton.isEnabled = busy == false && setupNeeded == false
setupButton?.isHidden = setupNeeded == false && settingUp == false
setupButton?.isEnabled = settingUp == false
glossaryCheck.isEnabled = busy == false && sourceLang == "en" && targetLang == "ja"
judgeMenuItem?.isEnabled = busy == false
translateModelItem?.isEnabled = busy == false
judgeModelItem?.isEnabled = busy == false
sourceLangItem?.isEnabled = busy == false
targetLangItem?.isEnabled = busy == false
stylePopup.isEnabled = busy == false && targetLang == "ja"
if settingUp {
guideLabel.stringValue = "セットアップ中です。終わるまでお待ちください。中断する場合は「中断」を押してください。"
} else if setupNeeded {
mark(setupButton, "初回セットアップが必要です。右のボタンを押してください。")
guideLabel.textColor = NSColor.systemOrange
} else if loadingPlamo {
guideLabel.stringValue = "翻訳モデル（\(translateModel)）を読み込んでいます。終わると自動で翻訳を始めます。中断する場合は「中断」を押してください。"
} else if finishedOK && judgeFailed {
mark(openButton, "翻訳と点検は完了しましたが、判定モデルを読み込めませんでした。次は「④ 出力フォルダを開く」を押してください。")
guideLabel.textColor = NSColor.systemOrange
guideLabel.font = NSFont.boldSystemFont(ofSize: 16)
} else if finishedOK {
mark(openButton, "完了しました。次は「④ 出力フォルダを開く」を押してください。")
guideLabel.textColor = NSColor.systemGreen
guideLabel.font = NSFont.boldSystemFont(ofSize: 16)
} else if waitingSwitch && judgeLoaded {
guideLabel.stringValue = "判定モデルへ切り替えました。自動で続行します。"
} else if waitingSwitch {
guideLabel.stringValue = "判定モデルへ自動で切り替えています。お待ちください。"
} else if process != nil {
guideLabel.stringValue = "実行中です。中断する場合は「中断」を押してください。"
} else if sameLanguage {
guideLabel.stringValue = "原文と訳文が同じ言語（\(sourceName)）です。設定メニューでどちらかを変更してください。"
guideLabel.textColor = NSColor.systemOrange
} else if pdfPath.isEmpty {
mark(chooseButton, "文書（PDF・テキスト）をこの画面へ落としてください（①で選ぶ、貼り付ける、でも同じです）。")
} else {
mark(runButton, "次は「③ 翻訳を開始」を押してください。モデルの読み込みも自動で行います。")
}
}


// PDF指定で自動開始: PLaMoがなければ読み込んでから翻訳を始める
func autoStart() {
guard process == nil, loadingPlamo == false else { return }
guard sourceLang != targetLang else { updateGuide(); return }
if plamoLoaded {
runPipeline()
return
}
loadingPlamo = true
loadCancelled = false
updateGuide()
appendLog("翻訳モデル（\(translateModel)）を読み込んでいます…\n")
runShell("curl -s --max-time 3 http://127.0.0.1:1234/v1/models >/dev/null 2>&1 || { [ -d \"/Applications/LM Studio.app\" ] || ~/.lmstudio/bin/lms daemon up >/dev/null 2>&1; ~/.lmstudio/bin/lms server start --port 1234 >/dev/null 2>&1; }; ~/.lmstudio/bin/lms load \(translateModel) --context-length 8192 -y > /tmp/uchi-load.log 2>&1; grep -a \"Model loaded successfully\\|Error\" /tmp/uchi-load.log | tail -2") { output in
self.appendLog(output + "\n")
if output.contains("Model loaded successfully") { self.plamoLoaded = true }
self.refreshModelStatus()
var waited = 0
Timer.scheduledTimer(withTimeInterval: 3, repeats: true) { timer in
waited += 3
if self.loadCancelled {
timer.invalidate()
} else if self.plamoLoaded {
timer.invalidate()
self.loadingPlamo = false
self.runPipeline()
} else if waited >= 120 {
timer.invalidate()
self.loadingPlamo = false
self.updateGuide()
self.guideLabel.stringValue = "翻訳モデルを読み込めませんでした。LM Studioの状態をご確認のうえ、②を押してください。"
}
}
}
}

func setPDF(_ path: String) {
guard process == nil, loadingPlamo == false, settingUp == false, setupNeeded == false else {
appendLog("実行中（またはセットアップ未了）のため、新しい文書は受け付けませんでした。終わってから落としてください: \(path)\n")
guideLabel.stringValue = "実行中です。終わるまでお待ちください。次の文書は、終わってから落としてください。"
return
}
finishedOK = false
judgeFailed = false
pdfPath = path
pathField.stringValue = path
openButton.isEnabled = true
appendLog("対象: \(path)\n")
updateGuide()
}

@objc func choosePDF() {
let panel = NSOpenPanel()
panel.allowedContentTypes = [.pdf, .plainText]
panel.allowsMultipleSelection = false
panel.canChooseDirectories = false
if panel.runModal() == NSApplication.ModalResponse.OK, let url = panel.url {
setPDF(url.path)
}
}

@objc func pasteText() {
let alert = NSAlert()
alert.messageText = "テキストを貼り付けてください"
alert.informativeText = "貼り付けたテキストを翻訳します（200万文字まで）。言語・文体・訳語集は、③「翻訳を開始」を押す前に選んでください。"
let scroll = NSScrollView(frame: NSRect(x: 0, y: 0, width: 520, height: 220))
scroll.hasVerticalScroller = true
let textView = NSTextView(frame: scroll.bounds)
textView.isEditable = true
textView.isSelectable = true
textView.font = NSFont.systemFont(ofSize: 14)
textView.autoresizingMask = [.width, .height]
scroll.documentView = textView
alert.accessoryView = scroll
alert.addButton(withTitle: "このテキストを使う")
alert.addButton(withTitle: "キャンセル")
alert.window.initialFirstResponder = textView
guard alert.runModal() == NSApplication.ModalResponse.alertFirstButtonReturn else { return }
let text = textView.string
guard text.trimmingCharacters(in: CharacterSet.whitespacesAndNewlines).isEmpty == false else {
appendLog("テキストが空のため、受け付けませんでした。\n")
return
}
guard text.count <= 2000000 else {
appendLog("テキストが長すぎます（200万文字まで）。ファイルで指定してください。\n")
return
}
let formatter = DateFormatter()
formatter.dateFormat = "yyyyMMdd-HHmmss"
let stem = "text-" + formatter.string(from: Date())
let dir = home + "/pdf-translate/text-input"
do {
try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
let path = dir + "/" + stem + ".txt"
try text.write(toFile: path, atomically: true, encoding: String.Encoding.utf8)
setPDF(path)
} catch {
appendLog("テキストを保存できませんでした: \(error.localizedDescription)\n")
}
}

func outputDirPath() -> String {
if currentOutputDir.isEmpty == false { return currentOutputDir }
let stem = ((pdfPath as NSString).lastPathComponent as NSString).deletingPathExtension
if outputBase.isEmpty == false { return outputBase + "/" + stem }
return (pdfPath as NSString).deletingLastPathComponent
}

@objc func chooseOutputBase() {
let panel = NSOpenPanel()
panel.canChooseDirectories = true
panel.canChooseFiles = false
panel.allowsMultipleSelection = false
panel.canCreateDirectories = true
panel.prompt = "出力先にする"
if panel.runModal() == NSApplication.ModalResponse.OK, let url = panel.url {
outputBase = url.path
UserDefaults.standard.set(outputBase, forKey: "outputBase")
outputField.stringValue = outputBase
currentOutputDir = ""
appendLog("出力先: \(outputBase)（この下の入力名ごとのフォルダへ保存します）\n")
}
}

@objc func clearOutputBase() {
outputBase = ""
UserDefaults.standard.removeObject(forKey: "outputBase")
outputField.stringValue = ""
currentOutputDir = ""
appendLog("出力先を既定（入力と同じフォルダ）に戻しました。\n")
}

@objc func copyResult() {
guard pdfPath.isEmpty == false else { return }
let stem = ((pdfPath as NSString).lastPathComponent as NSString).deletingPathExtension
let path = outputDirPath() + "/" + stem + "_" + targetLang + ".md"
guard let raw = try? String(contentsOfFile: path, encoding: String.Encoding.utf8) else {
appendLog("訳文ファイルが見つかりません: \(path)\n")
return
}
var lines: [String] = []
for line in raw.split(separator: "\n", omittingEmptySubsequences: false) {
let text = String(line)
if lines.isEmpty && text.hasPrefix("# ") { continue }
if text.hasPrefix("<!--") && text.hasSuffix("-->") { continue }
lines.append(text)
}
let result = lines.joined(separator: "\n").trimmingCharacters(in: CharacterSet.whitespacesAndNewlines)
let pasteboard = NSPasteboard.general
pasteboard.clearContents()
pasteboard.setString(result, forType: NSPasteboard.PasteboardType.string)
appendLog("訳文をコピーしました（\(result.count)文字）。\n")
}

@objc func refreshModelStatus() {
DispatchQueue.global(qos:.userInitiated).async {
let output = self.capture("/bin/zsh", ["-lc", "~/.lmstudio/bin/lms ps 2>/dev/null"])
let loaded = output.split(separator: "\n")
.filter { $0.contains("IDLE") || $0.contains("PROCESSING")}
.map { $0.split(separator: " ").first.map(String.init) ?? ""}
.filter {!$0.isEmpty}
DispatchQueue.main.async {
self.plamoLoaded = loaded.contains { $0.contains(self.translateModel) || self.translateModel.contains($0) }
self.judgeLoaded = loaded.contains { $0.contains(self.judgeModel) || self.judgeModel.contains($0) }
self.statusLabel.stringValue = loaded.isEmpty
? "読み込みなし"
: loaded.joined(separator: ", ")
self.updateGuide()
}
}
}

func capture(_ launchPath: String, _ arguments: [String]) -> String {
let proc = Process()
proc.executableURL = URL(fileURLWithPath: launchPath)
proc.arguments = arguments
let pipe = Pipe()
proc.standardOutput = pipe
proc.standardError = pipe
do { try proc.run()} catch { return ""}
let data = pipe.fileHandleForReading.readDataToEndOfFile()
proc.waitUntilExit()
return String(data: data, encoding: String.Encoding.utf8) ?? ""
}

@objc func startPressed() {
autoStart()
}

@objc func stopPipeline() {
if settingUp {
guard let proc = process else { return }
appendLog("\nセットアップを中断しています…（済んだ段階は残ります。再実行で続きから進みます）\n")
let pid = proc.processIdentifier
runShell("/usr/bin/pkill -TERM -P \(pid); kill -TERM \(pid)") { _ in }
return
}
if loadingPlamo {
loadCancelled = true
loadingPlamo = false
appendLog("\n読み込みを中断しました。\n")
runShell("/usr/bin/pkill -TERM -f 'lms load'") { _ in self.refreshModelStatus() }
updateGuide()
return
}
guard let proc = process else { return }
appendLog("\n中断しています…（完了分はキャッシュに残ります）\n")
let pid = proc.processIdentifier
runShell("/usr/bin/pkill -TERM -P \(pid); kill -TERM \(pid)") { _ in }
}

// 前提一式（スクリプト・Python環境・LM Studio・翻訳モデル）がそろっているか
func checkSetup() {
let fm = FileManager.default
var ok = fm.fileExists(atPath: pipelinePath)
&& fm.fileExists(atPath: pythonPath)
&& fm.fileExists(atPath: home + "/.lmstudio/bin/lms")
if ok {
ok = fm.fileExists(atPath: home + "/pdf-translate/.setup-done") || modelDownloaded()
}
setupNeeded = ok == false
updateGuide()
}

func modelDownloaded() -> Bool {
let root = home + "/.lmstudio/models"
func search(_ dir: String, _ depth: Int) -> Bool {
if depth > 4 { return false }
guard let items = try? FileManager.default.contentsOfDirectory(atPath: dir) else { return false }
for item in items {
if item.lowercased().contains("plamo-3-translate") { return true }
var isDir: ObjCBool = false
let path = dir + "/" + item
if FileManager.default.fileExists(atPath: path, isDirectory: &isDir), isDir.boolValue {
if search(path, depth + 1) { return true }
}
}
return false
}
return search(root, 0)
}

// アプリ同梱のセットアップ（setup.sh）を画面内で実行する
@objc func runSetup() {
guard settingUp == false, process == nil else { return }
guard let resource = Bundle.main.resourcePath else { return }
let script = resource + "/setup.sh"
guard FileManager.default.fileExists(atPath: script) else {
appendLog("同梱のセットアップ（setup.sh）が見つかりません。\n")
return
}
settingUp = true
setupNeeded = true
finishedOK = false
appendLog("\n=== 初回セットアップ ===\n")
appendLog("アプリ、スクリプト、Python環境、LM Studio、翻訳モデル（約5.3GB）を用意します。\n")
let proc = Process()
proc.executableURL = URL(fileURLWithPath: "/bin/bash")
proc.arguments = [script, "--from-app"]
var env = ProcessInfo.processInfo.environment
env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "")
proc.environment = env
let outPipe = Pipe()
proc.standardOutput = outPipe
proc.standardError = outPipe
process = proc
updateGuide()
outPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
let data = handle.availableData
guard data.isEmpty == false, let text = String(data: data, encoding: String.Encoding.utf8) else { return }
DispatchQueue.main.async {
self?.appendLog(text)
}
}
proc.terminationHandler = { [weak self] finished in
DispatchQueue.main.async {
outPipe.fileHandleForReading.readabilityHandler = nil
self?.process = nil
self?.settingUp = false
if finished.terminationStatus == 0 {
self?.appendLog("\n■■■■ セットアップ完了 ■■■■\n")
self?.appendLog("文書（PDF・テキスト）を落とすか、テキストを貼り付けて、③「翻訳を開始」を押してください。\n")
// セットアップが成功した事実を優先する（モデルの保存場所判定で
// 完了後も「必要です」と出し続けないため）
self?.setupNeeded = false
self?.updateGuide()
self?.refreshModelStatus()
} else {
self?.setupNeeded = true
self?.appendLog("\n■■■■ セットアップが止まりました（コード \(finished.terminationStatus)） ■■■■\n")
self?.appendLog("記録をご確認のうえ、「セットアップを開始」をもう一度押してください。済んだ段階は飛ばします。\n")
self?.updateGuide()
}
}
}
do {
try proc.run()
} catch {
appendLog("セットアップを実行できませんでした: \(error.localizedDescription)\n")
process = nil
settingUp = false
updateGuide()
}
}

@objc func runPipeline() {
guard process == nil else { return}
guard pdfPath.isEmpty == false else {
appendLog("先に文書（PDF・テキスト）を指定してください。\n")
return
}
var args = [pipelinePath, pdfPath]
args += ["--model", translateModel, "--judge-model", judgeModel]
args += ["--source-lang", sourceLang, "--target-lang", targetLang]
if judgeEnabled == false { args.append("--no-judge")}
if glossaryCheck.state == NSControl.StateValue.on && sourceLang == "en" && targetLang == "ja" {
if FileManager.default.fileExists(atPath: glossaryPath) {
args += ["--glossary", glossaryPath]
} else {
appendLog("訳語集 \(glossaryPath) がないため、訳語集なしで実行します。\n")
}
}
if stylePopup.indexOfSelectedItem == 1 { args += ["--style", "desumasu"]}
currentOutputDir = ""
if outputBase.isEmpty == false {
let stem = ((pdfPath as NSString).lastPathComponent as NSString).deletingPathExtension
currentOutputDir = outputBase + "/" + stem
do {
try FileManager.default.createDirectory(atPath: currentOutputDir, withIntermediateDirectories: true)
args += ["--out-dir", currentOutputDir]
appendLog("出力フォルダ: \(currentOutputDir)\n")
} catch {
appendLog("出力先を作成できませんでした: \(currentOutputDir)（\(error.localizedDescription)）\n")
currentOutputDir = ""
return
}
}

finishedOK = false
judgeFailed = false
appendLog("\n=== 実行: pipeline.py ===\n")
let proc = Process()
proc.executableURL = URL(fileURLWithPath: pythonPath)
proc.arguments = args
proc.currentDirectoryURL = URL(fileURLWithPath: home + "/pdf-translate")
var env = ProcessInfo.processInfo.environment
env["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + (env["PATH"] ?? "")
env["PYTHONUNBUFFERED"] = "1"
proc.environment = env

let outPipe = Pipe()
let inPipe = Pipe()
proc.standardOutput = outPipe
proc.standardError = outPipe
proc.standardInput = inPipe
stdinPipe = inPipe
process = proc
runButton.isEnabled = false
stopButton.isEnabled = true
updateGuide()

outPipe.fileHandleForReading.readabilityHandler = { [weak self] handle in
let data = handle.availableData
guard data.isEmpty == false, let text = String(data: data, encoding: String.Encoding.utf8) else { return}
DispatchQueue.main.async {
self?.handleOutput(text)
}
}
proc.terminationHandler = { [weak self] finished in
DispatchQueue.main.async {
outPipe.fileHandleForReading.readabilityHandler = nil
if finished.terminationStatus == 0 {
self?.appendLog("\n■■■■ 終了しました ■■■■\n")
} else {
self?.appendLog("\n■■■■ 失敗して終了しました（コード \(finished.terminationStatus)） ■■■■\n")
}
if finished.terminationStatus == 0 {
self?.stageLabel.stringValue = "段階: 完了"
self?.finishedOK = true
self?.progressBar.doubleValue = 100
} else {
self?.stageLabel.stringValue = "段階: 失敗（記録をご確認ください）"
}
if finished.terminationStatus == 0 {
self?.appendLog("訳文・対訳・点検報告は、入力と同じフォルダに出力されています。テキストの訳文は「訳文をコピー」でも写せます。\n")
}
self?.process = nil
self?.stdinPipe = nil
self?.continueButton?.isEnabled = false
self?.waitingSwitch = false
self?.stopButton.isEnabled = false
self?.updateGuide()
self?.refreshModelStatus()
if finished.terminationStatus == 0 { self?.openOutputFolder() }
}
}
do {
try proc.run()
} catch {
appendLog("実行できませんでした: \(error.localizedDescription)\n")
process = nil
runButton.isEnabled = true
}
}

@objc func sendContinue() {
guard let pipe = stdinPipe else { return}
pipe.fileHandleForWriting.write(Data("\n".utf8))
continueButton.isEnabled = false
waitingSwitch = false
updateGuide()
appendLog("（続行を送りました）\n")
}

@objc func openOutputFolder() {
guard pdfPath.isEmpty == false else { return}
NSWorkspace.shared.open(URL(fileURLWithPath: outputDirPath()))
}


func handleOutput(_ text: String) {
for rawLine in text.split(separator: "\n", omittingEmptySubsequences: false) {
let line = String(rawLine)
if line.hasPrefix("+ /") { continue }
if line.contains("段階1/3") {
stageLabel.stringValue = "段階1/3: 翻訳（\(translateModel)）"
progressBar.doubleValue = 0
} else if line.contains("段階2/3") {
stageLabel.stringValue = "段階2/3: 点検（機械的検査と逆翻訳照合）"
progressBar.doubleValue = 0
} else if line.contains("段階3/3") {
stageLabel.stringValue = "段階3/3: LLM判定（\(judgeModel)）"
progressBar.doubleValue = 0
}
if let open = line.firstIndex(of: "["),
let close = line.firstIndex(of: "]"), open < close {
let inside = line[line.index(after: open)..<close]
let parts = inside.split(separator: "/")
if parts.count == 2, let done = Double(parts[0]),
let total = Double(parts[1]), total > 0 {
progressBar.doubleValue = done / total * 100
let head = stageLabel.stringValue.components(separatedBy: " ― ").first ?? stageLabel.stringValue
stageLabel.stringValue = head + " ― " + String(parts[0]) + "/" + String(parts[1]) + " チャンク"
}
}
if line.contains("判定モデルを読み込めませんでした") { judgeFailed = true }
if line.contains("判定モデルへ自動で切り替えています") {
waitingSwitch = true
guideLabel.stringValue = "判定モデルへ自動で切り替えています。お待ちください。押すボタンはありません。"
}
if line.contains("段階3/3") { waitingSwitch = false }
if line.contains("キャッシュ使用") { continue }
appendLog(line + "\n")
}
}

func runShell(_ command: String, done: @escaping (String) -> Void) {
DispatchQueue.global(qos: .userInitiated).async {
let output = self.capture("/bin/zsh", ["-lc", command])
DispatchQueue.main.async { done(output) }
}
}

@objc func loadPlamo() {
if pdfPath.isEmpty == false {
autoStart()
return
}
loadingPlamo = true
loadCancelled = false
updateGuide()
appendLog("翻訳モデル（\(translateModel)）を読み込んでいます…\n")
runShell("curl -s --max-time 3 http://127.0.0.1:1234/v1/models >/dev/null 2>&1 || { [ -d \"/Applications/LM Studio.app\" ] || ~/.lmstudio/bin/lms daemon up >/dev/null 2>&1; ~/.lmstudio/bin/lms server start --port 1234 >/dev/null 2>&1; }; ~/.lmstudio/bin/lms load \(translateModel) --context-length 8192 -y > /tmp/uchi-load.log 2>&1; grep -a \"Model loaded successfully\\|Error\" /tmp/uchi-load.log | tail -2") { output in
self.appendLog(output + "\n")
self.loadingPlamo = false
self.refreshModelStatus()
}
}

@objc func unloadModels() {
appendLog("モデルを取り外しています…\n")
runShell("~/.lmstudio/bin/lms unload \(translateModel) 2>&1; ~/.lmstudio/bin/lms unload \(judgeModel) 2>&1") { output in
self.appendLog(output + "\n")
if output.contains("Model loaded successfully") { self.plamoLoaded = true }
self.refreshModelStatus()
}
}

func refreshModelMenus() {
runShell("curl -s http://127.0.0.1:1234/v1/models") { output in
var ids: [String] = []
if let data = output.data(using: .utf8),
let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
let arr = obj["data"] as? [[String: Any]] {
ids = arr.compactMap { $0["id"] as? String }.sorted()
}
ids = ids.filter { $0.lowercased().contains("embed") == false }
for current in [self.translateModel, self.judgeModel] where ids.contains(current) == false { ids.append(current) }
ids.sort()
for menu in [self.translateModelMenu, self.judgeModelMenu] {
menu?.removeAllItems()
}
for id in ids {
let a = NSMenuItem(title: id, action: #selector(self.selectTranslateModel(_:)), keyEquivalent: "")
a.state = id == self.translateModel ? NSControl.StateValue.on : NSControl.StateValue.off
self.translateModelMenu.addItem(a)
let b = NSMenuItem(title: id, action: #selector(self.selectJudgeModel(_:)), keyEquivalent: "")
b.state = id == self.judgeModel ? NSControl.StateValue.on : NSControl.StateValue.off
self.judgeModelMenu.addItem(b)
}
}
}

func menuWillOpen(_ menu: NSMenu) {
if menu === settingsMenu { refreshModelMenus() }
}

@objc func selectTranslateModel(_ sender: NSMenuItem) {
translateModel = sender.title
UserDefaults.standard.set(translateModel, forKey: "translateModel")
appendLog("設定: 翻訳モデル = \(translateModel)\n")
refreshModelMenus()
refreshModelStatus()
}

@objc func selectJudgeModel(_ sender: NSMenuItem) {
judgeModel = sender.title
UserDefaults.standard.set(judgeModel, forKey: "judgeModel")
appendLog("設定: 判定モデル = \(judgeModel)\n")
refreshModelMenus()
}

func refreshLanguageMenus() {
for menu in [sourceLangMenu, targetLangMenu] { menu?.removeAllItems() }
for lang in languages {
let a = NSMenuItem(title: "\(lang.name)（\(lang.code)）", action: #selector(selectSourceLang(_:)), keyEquivalent: "")
a.representedObject = lang.code
a.state = lang.code == sourceLang ? NSControl.StateValue.on : NSControl.StateValue.off
sourceLangMenu.addItem(a)
let b = NSMenuItem(title: "\(lang.name)（\(lang.code)）", action: #selector(selectTargetLang(_:)), keyEquivalent: "")
b.representedObject = lang.code
b.state = lang.code == targetLang ? NSControl.StateValue.on : NSControl.StateValue.off
targetLangMenu.addItem(b)
}
}

@objc func selectSourceLang(_ sender: NSMenuItem) {
guard let code = sender.representedObject as? String else { return }
sourceLang = code
UserDefaults.standard.set(sourceLang, forKey: "sourceLang")
appendLog("設定: 原文の言語 = \(sourceLang)\n")
refreshLanguageMenus()
updateGuide()
}

@objc func selectTargetLang(_ sender: NSMenuItem) {
guard let code = sender.representedObject as? String else { return }
targetLang = code
UserDefaults.standard.set(targetLang, forKey: "targetLang")
appendLog("設定: 訳文の言語 = \(targetLang)\n")
refreshLanguageMenus()
updateGuide()
}

@objc func toggleJudge() {
judgeEnabled.toggle()
UserDefaults.standard.set(judgeEnabled, forKey: "judgeEnabled")
judgeMenuItem.state = judgeEnabled ? NSControl.StateValue.on : NSControl.StateValue.off
appendLog(judgeEnabled ? "設定: LLM判定を行う（オン）\n" : "設定: LLM判定を行わない（オフ）\n")
}

@objc func copyLog() {
let pb = NSPasteboard.general
pb.clearContents()
pb.setString(logView.string, forType: .string)
appendLog("（記録をコピーしました）\n")
}

func appendLog(_ text: String) {
logView.textStorage?.append(NSAttributedString(
string: text,
attributes: [.font: NSFont.systemFont(ofSize: 13), .foregroundColor: NSColor.labelColor]))
logView.scrollToEndOfDocument(nil)
}
}

let app = NSApplication.shared
let delegate = AppDelegate()
app.delegate = delegate
app.setActivationPolicy(.regular)
app.run()

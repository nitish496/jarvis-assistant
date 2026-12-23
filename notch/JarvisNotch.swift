// Jarvis in the MacBook notch. A borderless panel sits over the camera notch: closed, it is two small
// "wings" either side of it (state on the left, the live core on the right); hover it and it opens
// down into a panel with the chat on the left and the core on the right. The content is the page
// http://127.0.0.1:8765/notch.html from Jarvis itself, so the notch and the dashboard always agree.
//
// Build: scripts/build_notch.sh   (makes notch/JarvisNotch.app; Jarvis starts it on launch)
import Cocoa
import IOKit.ps
import WebKit

let PORT = ProcessInfo.processInfo.environment["JARVIS_PORT"] ?? "8765"
let PAGE = URL(string: "http://127.0.0.1:\(PORT)/notch.html")!

final class NotchPanel: NSPanel {
    override var canBecomeKey: Bool { true }          // so the text box can take typing
    override var canBecomeMain: Bool { false }
    // macOS keeps windows out of the menu bar unless they opt out; this one belongs there.
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}

final class HoverView: NSView {
    var onHover: ((Bool) -> Void)?
    private var area: NSTrackingArea?
    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        if let a = area { removeTrackingArea(a) }
        let a = NSTrackingArea(rect: bounds, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
                               owner: self, userInfo: nil)
        addTrackingArea(a)
        area = a
    }
    override func mouseEntered(with event: NSEvent) { onHover?(true) }
    override func mouseExited(with event: NSEvent) { onHover?(false) }
}

final class Notch: NSObject, WKScriptMessageHandler, WKNavigationDelegate {
    let panel: NotchPanel
    let web: WKWebView
    var screen: NSScreen
    var notchW: CGFloat = 0
    var barH: CGFloat = 0
    var notchH: CGFloat = 0
    var tookFocus = false
    var lastMouse = NSEvent.mouseLocation
    let wing: CGFloat = 96
    let openW: CGFloat = 430
    let openH: CGFloat = 150

    var isOpen = false
    var hovering = false
    var typing = false
    var hold = false
    var speaking = false
    var closeTimer: Timer?
    var speakTimer: Timer?
    let debug = ProcessInfo.processInfo.environment["JARVIS_NOTCH_DEBUG"] != nil
    var pollTimer: Timer?
    var batteryTimer: Timer?
    var wasInside = false
    var stillPolls = 0                  // looks in a row at which the mouse had not moved

    static func notchScreen() -> NSScreen? {
        NSScreen.screens.first(where: { $0.safeAreaInsets.top > 0 }) ?? NSScreen.main
    }

    // The notch and menu bar size of the current screen; again after a dock, an undock or the lid opening.
    func measure() {
        let left = screen.auxiliaryTopLeftArea?.width ?? (screen.frame.width / 2 - 100)
        let right = screen.auxiliaryTopRightArea?.width ?? (screen.frame.width / 2 - 100)
        notchW = max(160, screen.frame.width - left - right)
        barH = max(24, screen.safeAreaInsets.top > 0 ? screen.safeAreaInsets.top : NSStatusBar.system.thickness)
        // the visible black notch is shorter than the menu-bar safe area: hover counts only the black part
        notchH = screen.safeAreaInsets.top > 0 ? (screen.safeAreaInsets.top * 0.75).rounded() : barH
    }

    override init() {
        screen = Notch.notchScreen()!

        let cfg = WKWebViewConfiguration()
        let content = WKUserContentController()
        cfg.userContentController = content
        web = WKWebView(frame: .zero, configuration: cfg)
        web.setValue(false, forKey: "drawsBackground")
        panel = NotchPanel(contentRect: .zero, styleMask: [.borderless, .nonactivatingPanel],
                           backing: .buffered, defer: false)
        super.init()
        measure()
        content.add(self, name: "notch")
        web.navigationDelegate = self

        panel.level = NSWindow.Level(rawValue: NSWindow.Level.mainMenu.rawValue + 3)   // above the menu bar
        panel.isOpaque = false
        panel.backgroundColor = .clear
        panel.hasShadow = false
        panel.isMovable = false
        panel.hidesOnDeactivate = false
        panel.isFloatingPanel = true
        panel.collectionBehavior = [.canJoinAllSpaces, .stationary, .fullScreenAuxiliary, .ignoresCycle]

        let host = HoverView()
        // Hover is decided by poll() alone (the cursor position against the zone). The window's own
        // mouse-enter events are not used: they ignored the zone and could leave the panel stuck open.
        web.translatesAutoresizingMaskIntoConstraints = false
        host.addSubview(web)
        NSLayoutConstraint.activate([
            web.leadingAnchor.constraint(equalTo: host.leadingAnchor),
            web.trailingAnchor.constraint(equalTo: host.trailingAnchor),
            web.topAnchor.constraint(equalTo: host.topAnchor),
            web.bottomAnchor.constraint(equalTo: host.bottomAnchor),
        ])
        panel.contentView = host
        panel.setFrame(frame(open: false), display: true)
        panel.ignoresMouseEvents = true
        // The menu-bar strip does not deliver mouse-enter events to a window, so watch the cursor itself
        // (no permission needed). 20 times a second feels instant; while the mouse rests, 6 times is enough to notice
        // it move, and lets the processor sleep.
        nextPoll()
        batteryTimer = Timer.scheduledTimer(withTimeInterval: 20, repeats: true) { [weak self] _ in self?.pushBattery() }
        batteryTimer?.tolerance = 5
        panel.orderFrontRegardless()
        web.load(URLRequest(url: PAGE))

        NotificationCenter.default.addObserver(forName: NSApplication.didChangeScreenParametersNotification,
                                               object: nil, queue: .main) { [weak self] _ in
            guard let s = self, let found = Notch.notchScreen() else { return }
            s.screen = found
            s.measure()
            s.panel.setFrame(s.frame(open: s.isOpen), display: true)
            s.web.evaluateJavaScript("window.notchSize(\(Int(s.notchW)), \(Int(s.barH)))")
        }
    }

    // The window is always the open size; only the page's shell grows and shrinks inside it. Resizing the
    // window itself reflowed the web view every frame, which is what made the close look chunky.
    func frame(open: Bool) -> NSRect {
        let f = screen.frame
        return NSRect(x: f.midX - openW / 2, y: f.maxY - openH, width: openW, height: openH)
    }

    // Where the cursor counts as "on the notch": the closed notch, or the whole open panel.
    func hitRect() -> NSRect {
        let f = screen.frame
        // Open: generous on every side, and up to the very top of the screen, so reaching the top edge never closes it.
        if isOpen { return frame(open: true).insetBy(dx: -10, dy: -10).union(NSRect(x: f.midX - openW / 2 - 10, y: f.maxY - 2, width: openW + 20, height: 40)) }
        // Closed: exactly the black notch itself (its real width and height), nothing around it.
        return NSRect(x: f.midX - notchW / 2, y: f.maxY - notchH, width: notchW, height: notchH)
    }

    // The battery, read from macOS directly, so it keeps changing even when Jarvis itself is offline.
    func batteryInfo() -> (Int, Bool)? {
        let info = IOPSCopyPowerSourcesInfo().takeRetainedValue()
        let list = IOPSCopyPowerSourcesList(info).takeRetainedValue() as Array
        for ps in list {
            guard let d = IOPSGetPowerSourceDescription(info, ps).takeUnretainedValue() as? [String: Any],
                  let cap = d[kIOPSCurrentCapacityKey] as? Int, let mx = d[kIOPSMaxCapacityKey] as? Int, mx > 0 else { continue }
            let charging = (d[kIOPSIsChargingKey] as? Bool) ?? false
            return (cap * 100 / mx, charging)
        }
        return nil
    }

    func pushBattery() {
        guard let (pct, charging) = batteryInfo() else { return }
        web.evaluateJavaScript("window.nativeBattery && window.nativeBattery(\(pct), \(charging ? "true" : "false"))")
    }

    func log(_ m: String) {
        guard let path = ProcessInfo.processInfo.environment["JARVIS_NOTCH_LOG"] else { return }
        let line = "\(Date().timeIntervalSince1970) \(m)\n"
        if let h = FileHandle(forWritingAtPath: path) { h.seekToEndOfFile(); h.write(line.data(using: .utf8)!); h.closeFile() }
        else { try? line.write(toFile: path, atomically: true, encoding: .utf8) }
    }

    func setOpen(_ on: Bool) {
        closeTimer?.invalidate()
        guard on != isOpen else { return }
        if debug { NSLog("notch t=%.3f setOpen(%d)", Date().timeIntervalSince1970.truncatingRemainder(dividingBy: 1000), on ? 1 : 0) }
        isOpen = on
        // Closed, the window lets clicks through to the menu bar and apps under the notch.
        if !on { typing = false; hold = false }      // a closed notch never stays out for a text box that lost focus
        panel.ignoresMouseEvents = !on
        web.evaluateJavaScript("window.notchOpen(\(on ? "true" : "false"))")
        // Opening alone never takes the keyboard: speech or a question must not catch what he is typing elsewhere.
        if on {
            panel.orderFrontRegardless()
        } else {
            panel.resignKey()
            if tookFocus { NSApp.deactivate(); tookFocus = false }     // hand the keyboard back to his app
        }
    }

    // Only when he reaches for the panel with the mouse: the text box, Cmd+V and Cmd+C then reach the page.
    func takeFocus() {
        tookFocus = true
        NSApp.activate(ignoringOtherApps: true)
        panel.makeKeyAndOrderFront(nil)
        web.evaluateJavaScript("window.notchFocus && window.notchFocus()")
    }

    func nextPoll() {
        let resting = !isOpen && !wasInside && stillPolls > 20            // a second without movement
        let t = Timer(timeInterval: resting ? 0.16 : 0.05, repeats: false) { [weak self] _ in
            self?.poll()
            self?.nextPoll()
        }
        t.tolerance = resting ? 0.03 : 0.005
        pollTimer = t
        RunLoop.main.add(t, forMode: .common)
    }

    func poll() {
        let m = NSEvent.mouseLocation
        stillPolls = m == lastMouse ? stillPolls + 1 : 0
        let f = screen.frame
        // a file being dragged across the top of the screen: open, so it can be dropped on the panel
        // Only a real drag up at the notch: the drag clipboard can keep an old file, so the mouse must be
        // pressed, in the top band of the screen, and horizontally over the notch.
        if NSEvent.pressedMouseButtons & 1 == 1, !isOpen, m.y >= f.maxY - 12, abs(m.x - f.midX) < notchW / 2,
           dragging() { log("open: drag"); setOpen(true) }
        let r = hitRect()
        // the very top edge counts: the cursor stops at maxY and never goes above it
        let inside = m.x >= r.minX && m.x <= r.maxX && m.y >= r.minY && m.y <= r.maxY + 1
        if inside != wasInside {
            wasInside = inside
            if debug { NSLog("notch t=%.3f hover=%d", Date().timeIntervalSince1970.truncatingRemainder(dividingBy: 1000), inside ? 1 : 0) }
            log("poll inside=\(inside) open=\(isOpen) y=\(Int(m.y - f.maxY)) x=\(Int(m.x - f.midX)) rect=\(r)")
            hover(inside)
        }
        // the mouse moved onto the open panel (not just resting where the panel appeared)
        if inside && isOpen && m != lastMouse && !panel.isKeyWindow { takeFocus() }
        lastMouse = m
    }

    func dragging() -> Bool {
        NSPasteboard(name: .drag).types?.contains(.fileURL) ?? false
    }

    func hover(_ inside: Bool) {
        hovering = inside
        if inside { log("open: hover at \(Int(NSEvent.mouseLocation.y - screen.frame.maxY)) pt from top"); setOpen(true) } else { closeSoon(after: 0.2) }
    }

    func closeSoon(after s: TimeInterval) {
        closeTimer?.invalidate()
        closeTimer = Timer.scheduledTimer(withTimeInterval: s, repeats: false) { [weak self] _ in
            guard let n = self else { return }
            if n.hovering || (n.typing && n.panel.isKeyWindow) || n.hold || n.speaking {
                if ProcessInfo.processInfo.environment["JARVIS_NOTCH_DEBUG"] != nil {
                    NSLog("notch stays open: hovering=%d typing=%d hold=%d speaking=%d", n.hovering, n.typing, n.hold, n.speaking)
                }
                return
            }
            n.setOpen(false)
        }
    }

    // messages from notch.js
    func userContentController(_ c: WKUserContentController, didReceive m: WKScriptMessage) {
        guard let d = m.body as? [String: Any] else { return }
        if let t = d["typing"] as? Bool { typing = t; if !t && !hovering { closeSoon(after: 1.5) } }
        if let h = d["hold"] as? Bool { hold = h; if h { log("open: hold from page"); setOpen(true) } else if !hovering { closeSoon(after: 1.0) } }
        if let sp = d["speaking"] as? Bool {
            // Speech only peeks: open for a few seconds to show the answer, then hide again even if Jarvis
            // is still talking. Hover keeps it open; moving away closes it at once.
            if sp { log("open: speaking"); setOpen(true); speaking = true
                speakTimer?.invalidate()
                speakTimer = Timer.scheduledTimer(withTimeInterval: 4.0, repeats: false) { [weak self] _ in
                    self?.speaking = false
                    if let n = self, !n.hovering { n.closeSoon(after: 0.1) }
                }
            } else { speaking = false; speakTimer?.invalidate(); if !hovering { closeSoon(after: 1.5) } }
        }
        if d["close"] as? Bool == true { typing = false; hovering = false; setOpen(false) }
        if d["dashboard"] as? Bool == true {
            let tab = d["tab"] as? String ?? ""
            NSWorkspace.shared.open(URL(string: "http://127.0.0.1:\(PORT)/" + (tab.isEmpty ? "" : "#\(tab)"))!)
        }
    }

    func webView(_ w: WKWebView, didFinish n: WKNavigation!) {
        web.evaluateJavaScript("window.notchSize(\(Int(notchW)), \(Int(barH))); window.notchOpen(\(isOpen))")
        pushBattery()
    }
    // Jarvis not running yet: try again every few seconds.
    func webView(_ w: WKWebView, didFailProvisionalNavigation n: WKNavigation!, withError e: Error) { retry() }
    func webView(_ w: WKWebView, didFail n: WKNavigation!, withError e: Error) { retry() }
    func retry() {
        DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in self?.web.load(URLRequest(url: PAGE)) }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)                    // no Dock icon, no menu bar of its own

// Cmd+C, Cmd+V, Cmd+X, Cmd+A and Cmd+Z only reach a web page through an Edit menu. A menu-less
// accessory app has none, so copy and paste silently did nothing. This adds the standard one (hidden).
let mainMenu = NSMenu()
let editItem = NSMenuItem()
let editMenu = NSMenu(title: "Edit")
for (title, sel, key) in [("Undo", "undo:", "z"), ("Redo", "redo:", "Z"), ("-", "", ""), ("Cut", "cut:", "x"),
                          ("Copy", "copy:", "c"), ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
    if title == "-" { editMenu.addItem(.separator()); continue }
    let item = NSMenuItem(title: title, action: Selector(sel), keyEquivalent: key)
    if key == "Z" { item.keyEquivalentModifierMask = [.command, .shift] }
    editMenu.addItem(item)
}
editItem.submenu = editMenu
mainMenu.addItem(editItem)
app.mainMenu = mainMenu

let notch = Notch()
app.run()

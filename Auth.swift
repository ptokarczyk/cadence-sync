import Cocoa
import WebKit

class LoginDelegate: NSObject, NSApplicationDelegate, WKNavigationDelegate {
 var window: NSWindow!
 var web: WKWebView!
 var timer: Timer?
 var sending = false
 let args = CommandLine.arguments
 func applicationDidFinishLaunching(_ notification: Notification) {
  NSApp.setActivationPolicy(.regular)
  window = NSWindow(contentRect: NSRect(x: 0,y: 0,width: 1000,height: 780),styleMask: [.titled,.closable,.resizable,.miniaturizable],backing: .buffered,defer: false)
  window.title = "Cadence Sync — zaloguj się do MyWhoosh"
  web = WKWebView(frame: window.contentView!.bounds)
  web.autoresizingMask = [.width,.height]; web.navigationDelegate = self
  window.contentView!.addSubview(web); window.center(); window.makeKeyAndOrderFront(nil); NSApp.activate(ignoringOtherApps: true)
  web.load(URLRequest(url: URL(string:"https://event.mywhoosh.com/user/login")!))
  timer = Timer.scheduledTimer(withTimeInterval: 1,repeats: true) { _ in self.capture() }
 }
 func capture() {
  guard !sending, web.url?.host == "event.mywhoosh.com" else { return }
  web.evaluateJavaScript("JSON.stringify({token:localStorage.getItem('webToken'),uuid:localStorage.getItem('uuid')})") { result,error in
   guard let s = result as? String, let data = s.data(using:.utf8),let values = try? JSONSerialization.jsonObject(with:data) as? [String:Any],let token = values["token"] as? String, token.count > 30, let uuid = values["uuid"] as? String, !uuid.isEmpty else {return}
   guard self.args.count >= 3 else {return}
   self.sending = true
   var req=URLRequest(url:URL(string:self.args[1]+"/api/whoosh-session")!)
   req.httpMethod="POST";req.httpBody=data;req.setValue("application/json",forHTTPHeaderField:"Content-Type");req.setValue(self.args[2],forHTTPHeaderField:"X-Cadence-Key")
   URLSession.shared.dataTask(with:req) { _,response,_ in
    DispatchQueue.main.async {
     if (response as? HTTPURLResponse)?.statusCode == 200 { NSApp.terminate(nil) } else {self.sending=false}
    }
   }.resume()
  }
 }
 func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication)->Bool {return true}
}
let delegate=LoginDelegate();NSApplication.shared.delegate=delegate;NSApplication.shared.run()

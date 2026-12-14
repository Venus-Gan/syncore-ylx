#[cfg(target_os = "linux")]
use tauri::WebviewWindow;

/// Desktop 页面和 API 都由同一回环 Host 提供。系统代理会把回环请求交给外部代理，
/// 可能导致窗口空白；只对 WebKit 本地窗口禁用代理，不改变系统或 Provider 网络配置。
#[cfg(target_os = "linux")]
pub fn require_loopback_only(window: &WebviewWindow) -> tauri::Result<()> {
    use webkit2gtk::{WebContextExt, WebViewExt, WebsiteDataManagerExt};
    window.with_webview(|platform| {
        let webview = platform.inner();
        let context = webview.context().expect("Linux WebView 必须有 WebContext");
        let manager = context
            .website_data_manager()
            .expect("Linux WebView 必须有 WebsiteDataManager");
        manager.set_network_proxy_settings(webkit2gtk::NetworkProxyMode::NoProxy, None);
    })
}

#[cfg(not(target_os = "linux"))]
pub fn require_loopback_only(_window: &tauri::WebviewWindow) -> tauri::Result<()> {
    Ok(())
}

mod cli;
mod host;
mod linux_webview;
#[cfg(unix)]
mod unix_signals;

use cli::LaunchOptions;
use host::{HostOptions, HostProcess};
use std::sync::Arc;
use tauri::{Manager, RunEvent, WindowEvent};

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let options = LaunchOptions::parse(std::env::args_os().skip(1)).unwrap_or_else(|error| {
        eprintln!("云灵汐启动参数错误：{error}");
        std::process::exit(2);
    });

    let host = Arc::new(
        HostProcess::spawn(HostOptions::from(&options)).unwrap_or_else(|error| {
            eprintln!("云灵汐无法启动 Python Host：{error}");
            std::process::exit(1);
        }),
    );
    #[cfg(unix)]
    unix_signals::install(host.clone());

    let origin = host.origin().to_owned();
    let endpoint = host.health_endpoint().to_owned();
    let application = tauri::Builder::default()
        .manage(host)
        .setup(move |app| {
            let window = app.get_webview_window("main").ok_or("main 窗口不存在")?;
            linux_webview::require_loopback_only(&window)?;
            let url = origin.parse().map_err(|error| {
                std::io::Error::new(
                    std::io::ErrorKind::InvalidInput,
                    format!("Host URL 无效：{error}"),
                )
            })?;
            window.navigate(url)?;
            window.show()?;
            window.set_focus()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .unwrap_or_else(|error| {
            eprintln!("云灵汐 Desktop Shell 初始化失败：{error}");
            std::process::exit(1);
        });

    eprintln!("云灵汐 Host 健康检查通过：{endpoint}");
    application.run(|app, event| match event {
        RunEvent::WindowEvent {
            event: WindowEvent::CloseRequested { .. },
            ..
        }
        | RunEvent::ExitRequested { .. } => {
            if let Some(host) = app.try_state::<Arc<HostProcess>>() {
                host.stop();
            }
        }
        _ => {}
    });
}

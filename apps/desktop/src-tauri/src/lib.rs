mod cli;
mod desktop_log;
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

    #[cfg(unix)]
    let signals = unix_signals::register().unwrap_or_else(|_| {
        eprintln!("注册 Unix 终止信号失败");
        std::process::exit(1);
    });
    let host = HostProcess::spawn(HostOptions::from(&options), |_host| {
        #[cfg(unix)]
        unix_signals::install(signals, _host)?;
        Ok(())
    })
    .unwrap_or_else(|error| {
        eprintln!("云灵汐无法启动 Python Host：{error}");
        std::process::exit(1);
    });

    let origin = host.origin().to_owned();
    let application = tauri::Builder::default()
        .manage(host.clone())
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
        .unwrap_or_else(|_| {
            host.fail("DESKTOP_INIT_FAILED");
            host.stop();
            eprintln!("云灵汐 Desktop Shell 初始化失败");
            std::process::exit(1);
        });

    application.run(|app, event| match event {
        RunEvent::WindowEvent {
            event: WindowEvent::CloseRequested { .. },
            ..
        }
        | RunEvent::ExitRequested { .. }
        | RunEvent::Exit => {
            if let Some(host) = app.try_state::<Arc<HostProcess>>() {
                host.stop();
            }
        }
        _ => {}
    });
}

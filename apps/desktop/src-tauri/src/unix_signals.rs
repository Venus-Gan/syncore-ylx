use crate::host::HostProcess;
use signal_hook::{consts::signal::SIGINT, consts::signal::SIGTERM, iterator::Signals};
use std::{io, process, sync::Arc, thread};

pub fn register() -> io::Result<Signals> {
    Signals::new([SIGTERM, SIGINT])
}

/// 信号处理只负责通知普通线程；Host 的等待与 kill 不进入 async-signal handler。
pub fn install(mut signals: Signals, host: &Arc<HostProcess>) -> io::Result<()> {
    let host = Arc::downgrade(host);
    thread::Builder::new()
        .name("desktop-shutdown".to_owned())
        .spawn(move || {
            if let Some(signal) = signals.forever().next() {
                if let Some(host) = host.upgrade() {
                    host.cancel(signal);
                }
                process::exit(128 + signal);
            }
        })?;
    Ok(())
}

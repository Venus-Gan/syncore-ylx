use crate::host::HostProcess;
use signal_hook::{consts::signal::SIGINT, consts::signal::SIGTERM, iterator::Signals};
use std::{process, sync::Arc, thread};

/// 信号处理只负责通知普通线程；Host 的等待与 kill 不进入 async-signal handler。
pub fn install(host: Arc<HostProcess>) {
    let mut signals = Signals::new([SIGTERM, SIGINT]).expect("注册 Unix 终止信号失败");
    thread::Builder::new()
        .name("desktop-shutdown".to_owned())
        .spawn(move || {
            if let Some(signal) = signals.forever().next() {
                host.stop();
                process::exit(128 + signal);
            }
        })
        .expect("启动 Desktop 退出监听器失败");
}

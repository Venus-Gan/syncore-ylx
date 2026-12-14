use chrono::{SecondsFormat, Utc};
use serde_json::{Value, json};
use std::{
    fs::{self, File, OpenOptions},
    io::{self, Write},
    path::Path,
};
use uuid::Uuid;

/// Shell 只持有本次启动的有限生命周期事件；业务日志和轮转由 Host 独占。
pub struct DesktopLog {
    file: File,
    pub operation_id: String,
    pub trace_id: String,
}

impl DesktopLog {
    pub fn open(data_dir: &Path) -> io::Result<Self> {
        let directory = data_dir.join("logs");
        fs::create_dir_all(&directory)?;
        let mut options = OpenOptions::new();
        options.create(true).write(true).truncate(false);
        #[cfg(unix)]
        {
            use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
            fs::set_permissions(&directory, fs::Permissions::from_mode(0o700))?;
            options.mode(0o600).custom_flags(libc::O_NOFOLLOW);
        }
        let file = options.open(directory.join("desktop.jsonl"))?;
        // 已有进程仍持有日志时拒绝启动，不覆盖正在运行的实例。
        file.try_lock()?;
        #[cfg(unix)]
        {
            use std::os::unix::fs::PermissionsExt;
            file.set_permissions(fs::Permissions::from_mode(0o600))?;
        }
        file.set_len(0)?;
        Ok(Self {
            file,
            operation_id: format!("op_{}", Uuid::new_v4().simple()),
            trace_id: Uuid::new_v4().simple().to_string(),
        })
    }

    /// 只传入固定事件、错误码与受控数值，禁止原始异常、命令参数或子进程输出。
    pub fn record(
        &self,
        event: &'static str,
        level: &'static str,
        message: &'static str,
        fields: Value,
    ) {
        let mut row = json!({
            "schema_version": 1, "environment": "local", "service": "desktop",
            "service_version": env!("CARGO_PKG_VERSION"),
            "timestamp": Utc::now().to_rfc3339_opts(SecondsFormat::Millis, true),
            "level": level, "event": event, "message": message,
            "operation_id": self.operation_id, "trace_id": self.trace_id,
        });
        if let Value::Object(extra) = fields {
            row.as_object_mut().unwrap().extend(extra);
        }
        if writeln!(&self.file, "{row}").is_err() {
            eprintln!("Desktop 日志写入失败");
        }
    }
}

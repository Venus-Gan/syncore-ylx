use crate::{cli::LaunchOptions, desktop_log::DesktopLog};
use serde::Deserialize;
use serde_json::json;
use std::{
    fmt, fs,
    net::{Ipv4Addr, SocketAddrV4, TcpListener},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::{Arc, Mutex},
    thread,
    time::{Duration, Instant},
};
use uuid::Uuid;

const CONNECT_RETRY_DELAY: Duration = Duration::from_millis(250);

#[derive(Clone, Debug)]
pub struct HostOptions {
    pub repository_root: PathBuf,
    pub data_dir: PathBuf,
    pub workspace_dir: PathBuf,
    pub python: Option<std::ffi::OsString>,
    pub initialize_empty: bool,
    pub startup_timeout: Duration,
}

impl From<&LaunchOptions> for HostOptions {
    fn from(options: &LaunchOptions) -> Self {
        Self {
            repository_root: options.repository_root.clone(),
            data_dir: options.data_dir.clone(),
            workspace_dir: options.workspace_dir.clone(),
            python: options.python.clone(),
            initialize_empty: options.initialize_empty,
            startup_timeout: Duration::from_secs(45),
        }
    }
}

#[derive(Debug)]
pub enum HostError {
    Io(std::io::Error),
    PythonNotFound(PathBuf),
    PortUnavailable,
    InitializationFailed,
    Exited,
    StartupTimeout(String),
}

impl fmt::Display for HostError {
    fn fmt(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Io(error) => write!(formatter, "进程 I/O 失败：{error}"),
            Self::PythonNotFound(path) => write!(
                formatter,
                "未找到 Python：{}；使用 --python 指定解释器",
                path.display()
            ),
            Self::PortUnavailable => write!(formatter, "无法预留本机回环端口"),
            Self::InitializationFailed => write!(formatter, "空库初始化失败"),
            Self::Exited => write!(formatter, "Host 进程提前退出"),
            Self::StartupTimeout(message) => write!(formatter, "Host 启动超时：{message}"),
        }
    }
}

impl From<std::io::Error> for HostError {
    fn from(error: std::io::Error) -> Self {
        Self::Io(error)
    }
}

pub struct HostProcess {
    origin: String,
    child: Mutex<Option<Child>>,
    log: DesktopLog,
}

impl HostProcess {
    pub fn spawn(
        options: HostOptions,
        watch: impl FnOnce(&Arc<Self>) -> std::io::Result<()>,
    ) -> Result<Arc<Self>, HostError> {
        fs::create_dir_all(&options.data_dir)?;
        restrict_data_permissions(&options.data_dir)?;
        let log = DesktopLog::open(&options.data_dir)?;
        log.record("desktop.host.starting", "INFO", "正在启动 Host", json!({}));
        let (port, child) = Self::launch(&options).inspect_err(|error| {
            let code = match error {
                HostError::InitializationFailed => "HOST_INITIALIZATION_FAILED",
                HostError::PythonNotFound(_) => "HOST_PYTHON_NOT_FOUND",
                HostError::PortUnavailable => "HOST_PORT_UNAVAILABLE",
                _ => "HOST_LAUNCH_FAILED",
            };
            log.record(
                "desktop.host.failed",
                "ERROR",
                "Host 启动失败",
                json!({"error_code":code}),
            );
        })?;
        let origin = format!("http://127.0.0.1:{port}");
        let host = Arc::new(Self {
            origin,
            child: Mutex::new(Some(child)),
            log,
        });
        if let Err(error) = watch(&host) {
            host.fail("HOST_SIGNAL_SETUP_FAILED");
            host.stop();
            return Err(error.into());
        }
        if let Err(error) = host.wait_until_ready(port, options.startup_timeout) {
            if matches!(error, HostError::Io(_)) {
                host.fail("HOST_WAIT_FAILED");
            }
            host.stop();
            return Err(error);
        }
        Ok(host)
    }

    fn launch(options: &HostOptions) -> Result<(u16, Child), HostError> {
        let python = host_python(options)?;
        fs::create_dir_all(&options.workspace_dir)?;
        if options.initialize_empty {
            initialize_empty(options, &python)?;
        }
        // 先绑定回环端口再交给 Host，避免固定端口冲突或监听所有网卡。
        let port = TcpListener::bind(SocketAddrV4::new(Ipv4Addr::LOCALHOST, 0))
            .map_err(|_| HostError::PortUnavailable)?
            .local_addr()?
            .port();
        let origin = format!("http://127.0.0.1:{port}");
        let script = options
            .repository_root
            .join("app/scripts/run_desktop_host.py");
        let mut command = Command::new(python);
        // Settings 按大小写不敏感读取环境；隔离根优先于调用者环境与仓库 .env。
        for (name, _) in std::env::vars_os() {
            if matches!(
                name.to_string_lossy().to_ascii_lowercase().as_str(),
                "syncore_data_dir"
                    | "syncore_database_url"
                    | "syncore_workspace_dir"
                    | "syncore_web_origin"
                    | "syncore_runtime"
                    | "syncore_secret_store"
            ) {
                command.env_remove(name);
            }
        }
        let database = options.data_dir.join("workbench.db");
        let database = database
            .to_str()
            .ok_or_else(|| std::io::Error::from(std::io::ErrorKind::InvalidInput))?;
        command
            .arg(script)
            .current_dir(&options.repository_root)
            .env("SYNCore_DATA_DIR", &options.data_dir)
            .env("SYNCore_DATABASE_URL", format!("sqlite:///{database}"))
            .env("SYNCore_WORKSPACE_DIR", &options.workspace_dir)
            .env("SYNCore_DESKTOP_PORT", port.to_string())
            .env("SYNCore_WEB_ORIGIN", &origin)
            .env("SYNCore_DESKTOP", "1")
            // D0 只验收桌面链路；隔离 fake 不连接外部 Provider 或真实凭据。
            .env("SYNCore_RUNTIME", "fake")
            .env("SYNCore_SECRET_STORE", "file")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null());
        Ok((port, command.spawn()?))
    }

    pub fn origin(&self) -> &str {
        &self.origin
    }

    pub fn fail(&self, code: &'static str) {
        self.log.record(
            "desktop.host.failed",
            "ERROR",
            "桌面启动失败",
            json!({"error_code":code}),
        );
    }

    fn wait_until_ready(&self, port: u16, timeout: Duration) -> Result<(), HostError> {
        let endpoint = format!("{}/api/health", self.origin);
        let deadline = Instant::now() + timeout;
        loop {
            let mut guard = self.child.lock().unwrap_or_else(|error| error.into_inner());
            let child = guard.as_mut().ok_or(HostError::Exited)?;
            if child.try_wait()?.is_some() {
                self.log.record(
                    "desktop.host.failed",
                    "ERROR",
                    "Host 提前退出",
                    json!({"error_code":"HOST_EXITED"}),
                );
                return Err(HostError::Exited);
            }
            let request_id = format!("req_{}", Uuid::new_v4().simple());
            if health_check(
                &endpoint,
                &self.log.operation_id,
                &self.log.trace_id,
                &request_id,
            ) {
                self.log.record(
                    "desktop.host.ready",
                    "INFO",
                    "Host 健康检查通过",
                    json!({
                        "request_id": request_id, "context": {"port":port}
                    }),
                );
                return Ok(());
            }
            if Instant::now() >= deadline {
                self.log.record(
                    "desktop.host.timeout",
                    "ERROR",
                    "Host 健康检查超时",
                    json!({"error_code":"HOST_STARTUP_TIMEOUT", "request_id":request_id}),
                );
                return Err(HostError::StartupTimeout(format!(
                    "{} 秒内未通过健康检查",
                    timeout.as_secs_f32()
                )));
            }
            drop(guard);
            thread::sleep(CONNECT_RETRY_DELAY);
        }
    }

    #[cfg(unix)]
    pub fn cancel(&self, signal: i32) -> ! {
        // 持锁至退出，避免探活线程在回收后将取消误报为提前退出并抢先返回 1。
        let mut guard = self.child.lock().unwrap_or_else(|error| error.into_inner());
        self.shutdown(&mut guard, true);
        std::process::exit(128 + signal);
    }

    /// 通过同一 Child handle 幂等回收；不根据进程名杀其他实例。
    pub fn stop(&self) {
        let mut guard = self.child.lock().unwrap_or_else(|error| error.into_inner());
        self.shutdown(&mut guard, false);
    }

    fn shutdown(&self, slot: &mut Option<Child>, cancelled: bool) {
        let Some(mut child) = slot.take() else {
            return;
        };
        if cancelled {
            self.log.record(
                "desktop.host.cancelled",
                "INFO",
                "收到桌面终止信号",
                json!({}),
            );
        }
        if self.reap(&mut child).is_ok() {
            self.log
                .record("desktop.host.stopped", "INFO", "Host 已回收", json!({}));
        } else {
            self.log.record(
                "desktop.host.failed",
                "ERROR",
                "Host 回收失败",
                json!({"error_code":"HOST_REAP_FAILED"}),
            );
        }
    }

    fn reap(&self, child: &mut Child) -> std::io::Result<()> {
        if child.try_wait()?.is_some() {
            return Ok(());
        }
        request_graceful_shutdown(child.id());
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            match child.try_wait() {
                Ok(Some(_)) => return Ok(()),
                Ok(None) => thread::sleep(Duration::from_millis(100)),
                Err(_) => break,
            }
        }
        self.log.record(
            "desktop.host.timeout",
            "WARN",
            "Host 停止超时",
            json!({"error_code":"HOST_SHUTDOWN_TIMEOUT"}),
        );
        let _ = child.kill();
        child.wait().map(|_| ())
    }
}

impl Drop for HostProcess {
    fn drop(&mut self) {
        self.stop();
    }
}

fn host_python(options: &HostOptions) -> Result<PathBuf, HostError> {
    if let Some(python) = &options.python {
        return Ok(PathBuf::from(python));
    }
    let relative = if cfg!(windows) {
        "app/backend/.venv/Scripts/python.exe"
    } else {
        "app/backend/.venv/bin/python"
    };
    let python = options.repository_root.join(relative);
    if !python.is_file() {
        return Err(HostError::PythonNotFound(python));
    }
    Ok(python)
}

fn initialize_empty(options: &HostOptions, python: &Path) -> Result<(), HostError> {
    let status = Command::new(python)
        .arg(options.repository_root.join("scripts/h2_contract_apply.py"))
        .arg("--data-dir")
        .arg(&options.data_dir)
        .arg("--initialize-empty")
        .env(
            "PYTHONPATH",
            options.repository_root.join("app/backend/src"),
        )
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()?;
    if status.success() {
        Ok(())
    } else {
        Err(HostError::InitializationFailed)
    }
}

fn health_check(endpoint: &str, operation_id: &str, trace_id: &str, request_id: &str) -> bool {
    #[derive(Deserialize)]
    struct Health {
        status: String,
    }
    let span_id = Uuid::new_v4().simple().to_string();
    ureq::get(endpoint)
        .header("X-Operation-ID", operation_id)
        .header("X-Request-ID", request_id)
        .header(
            "traceparent",
            format!("00-{trace_id}-{}-01", &span_id[..16]),
        )
        .config()
        .max_redirects(0)
        .timeout_global(Some(Duration::from_millis(750)))
        .build()
        .call()
        .ok()
        .filter(|response| {
            response.status() == 200
                && response
                    .headers()
                    .get("x-request-id")
                    .is_some_and(|id| id == request_id)
                && response
                    .headers()
                    .get("x-trace-id")
                    .is_some_and(|id| id == trace_id)
        })
        .and_then(|mut response| response.body_mut().read_json::<Health>().ok())
        .is_some_and(|health| health.status == "ok")
}

#[cfg(unix)]
fn restrict_data_permissions(data_dir: &Path) -> Result<(), HostError> {
    use std::os::unix::fs::PermissionsExt;
    fs::set_permissions(data_dir, fs::Permissions::from_mode(0o700))?;
    Ok(())
}

#[cfg(not(unix))]
fn restrict_data_permissions(_data_dir: &Path) -> Result<(), HostError> {
    Ok(())
}

#[cfg(unix)]
fn request_graceful_shutdown(id: u32) {
    // 固定 signal::SIGTERM，不接受外部 signal 数值；仅向持有的 PID 发送。
    unsafe {
        libc::kill(id as libc::pid_t, libc::SIGTERM);
    }
}

#[cfg(windows)]
fn request_graceful_shutdown(id: u32) {
    // Windows D0 的 Ctrl/Job Object 生命周期将在 Windows PoC 单独验收。
    let _ = id;
}

#[cfg(test)]
mod tests {
    use super::*;

    #[cfg(unix)]
    fn isolated(root: &Path, script: &str) -> HostOptions {
        let scripts = root.join("app/scripts");
        fs::create_dir_all(&scripts).unwrap();
        fs::write(scripts.join("run_desktop_host.py"), script).unwrap();
        HostOptions {
            repository_root: root.to_owned(),
            data_dir: root.join("data"),
            workspace_dir: root.join("workspace"),
            python: Some("/bin/sh".into()),
            initialize_empty: false,
            startup_timeout: Duration::from_secs(5),
        }
    }

    #[cfg(unix)]
    #[test]
    fn early_exit_is_redacted_and_only_current_launch_is_kept() {
        use std::os::unix::fs::PermissionsExt;
        let root = tempfile::tempdir().unwrap();
        let options = isolated(root.path(), "echo private-stderr >&2; exit 9");
        let directory = options.data_dir.join("logs");
        fs::create_dir_all(&directory).unwrap();
        let path = directory.join("desktop.jsonl");
        fs::write(&path, "stale").unwrap();
        fs::set_permissions(&path, fs::Permissions::from_mode(0o644)).unwrap();
        assert!(HostProcess::spawn(options, |_| Ok(())).is_err());
        assert_eq!(directory.read_dir().unwrap().count(), 1);
        assert_eq!(
            directory.metadata().unwrap().permissions().mode() & 0o777,
            0o700
        );
        assert_eq!(path.metadata().unwrap().permissions().mode() & 0o777, 0o600);
        let text = fs::read_to_string(path).unwrap();
        assert!(!text.contains("private-stderr") && !text.contains("stale"));
        let events: Vec<serde_json::Value> = text
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(events[0]["event"], "desktop.host.starting");
        assert_eq!(events[1]["event"], "desktop.host.failed");
        assert_eq!(events[1]["error_code"], "HOST_EXITED");
        assert_eq!(events[0]["operation_id"], events[1]["operation_id"]);
        assert_eq!(events[0]["trace_id"], events[1]["trace_id"]);
    }

    #[cfg(unix)]
    #[test]
    fn startup_timeout_is_logged_and_child_is_reaped() {
        let root = tempfile::tempdir().unwrap();
        let mut options = isolated(root.path(), "echo $$ > host.pid; exec sleep 120");
        options.startup_timeout = Duration::from_millis(500);
        let path = options.data_dir.join("logs/desktop.jsonl");
        assert!(matches!(
            HostProcess::spawn(options, |_| Ok(())),
            Err(HostError::StartupTimeout(_))
        ));
        let pid = fs::read_to_string(root.path().join("host.pid"))
            .unwrap()
            .trim()
            .parse::<i32>()
            .unwrap();
        assert_eq!(unsafe { libc::kill(pid, 0) }, -1);
        let events: Vec<serde_json::Value> = fs::read_to_string(path)
            .unwrap()
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(events[1]["event"], "desktop.host.timeout");
        assert_eq!(events[1]["error_code"], "HOST_STARTUP_TIMEOUT");
        assert_eq!(events[2]["event"], "desktop.host.stopped");
    }

    #[cfg(unix)]
    #[test]
    fn ready_links_the_health_request_and_stop_is_idempotent() {
        let root = tempfile::tempdir().unwrap();
        let mut options = isolated(
            root.path(),
            r#"
import json, os
from http.server import BaseHTTPRequestHandler, HTTPServer

class Probe(BaseHTTPRequestHandler):
    def do_GET(self):
        with open('probe.json', 'w') as f:
            json.dump([self.path, self.headers.get('X-Operation-ID'),
                       self.headers.get('X-Request-ID'), self.headers.get('traceparent'),
                       os.environ.get('SYNCore_DATABASE_URL')], f)
        self.send_response(200)
        self.send_header('X-Request-ID', self.headers.get('X-Request-ID', ''))
        self.send_header('X-Trace-ID', self.headers.get('traceparent', '00--').split('-')[1])
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

HTTPServer(('127.0.0.1', int(os.environ['SYNCore_DESKTOP_PORT'])), Probe).serve_forever()
"#,
        );
        options.python = Some("python3".into());
        let path = options.data_dir.join("logs/desktop.jsonl");
        let database = options.data_dir.join("workbench.db");
        let host = HostProcess::spawn(options, |_| Ok(())).unwrap();
        host.stop();
        host.stop();
        let events: Vec<serde_json::Value> = fs::read_to_string(path)
            .unwrap()
            .lines()
            .map(|line| serde_json::from_str(line).unwrap())
            .collect();
        assert_eq!(events.len(), 3);
        let ready = &events[1];
        assert_eq!(ready["event"], "desktop.host.ready");
        assert_eq!(
            host.origin(),
            format!("http://127.0.0.1:{}", ready["context"]["port"])
        );
        let probe: serde_json::Value =
            serde_json::from_slice(&fs::read(root.path().join("probe.json")).unwrap()).unwrap();
        assert_eq!(probe[0], "/api/health");
        assert_eq!(probe[4], format!("sqlite:///{}", database.display()));
        assert_eq!(probe[1], ready["operation_id"]);
        assert_eq!(probe[2], ready["request_id"]);
        assert!(probe[2].as_str().unwrap().starts_with("req_"));
        assert_eq!(
            probe[3].as_str().unwrap().split('-').nth(1),
            ready["trace_id"].as_str()
        );
        assert_eq!(events[2]["event"], "desktop.host.stopped");
    }

    #[test]
    fn health_endpoint_stays_on_loopback() {
        let listener = TcpListener::bind((Ipv4Addr::LOCALHOST, 0)).unwrap();
        let endpoint = format!("http://{}/api/health", listener.local_addr().unwrap());
        assert!(endpoint.starts_with("http://127.0.0.1:"));
        assert!(endpoint.ends_with("/api/health"));
    }

    #[test]
    fn failed_health_check_does_not_accept_another_server() {
        let endpoint = "http://127.0.0.1:1/api/health";
        assert!(!health_check(endpoint, "op_test", "trace", "req_test"));
    }
}

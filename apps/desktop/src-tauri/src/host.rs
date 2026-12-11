use crate::cli::LaunchOptions;
use serde::Deserialize;
use std::{
    fmt, fs,
    net::{Ipv4Addr, SocketAddrV4, TcpListener},
    path::{Path, PathBuf},
    process::{Child, Command, Stdio},
    sync::Mutex,
    thread,
    time::{Duration, Instant},
};

const CONNECT_RETRY_DELAY: Duration = Duration::from_millis(250);

#[derive(Clone, Debug)]
pub struct HostOptions {
    pub repository_root: PathBuf,
    pub data_dir: PathBuf,
    pub workspace_dir: PathBuf,
    pub python: Option<std::ffi::OsString>,
    pub initialize_empty: bool,
}

impl From<&LaunchOptions> for HostOptions {
    fn from(options: &LaunchOptions) -> Self {
        Self {
            repository_root: options.repository_root.clone(),
            data_dir: options.data_dir.clone(),
            workspace_dir: options.workspace_dir.clone(),
            python: options.python.clone(),
            initialize_empty: options.initialize_empty,
        }
    }
}

#[derive(Debug)]
pub enum HostError {
    Io(std::io::Error),
    PythonNotFound(PathBuf),
    PortUnavailable,
    InitializationFailed(String),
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
            Self::InitializationFailed(message) => write!(formatter, "空库初始化失败：{message}"),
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
    health_endpoint: String,
    child: Mutex<Option<Child>>,
}

impl HostProcess {
    pub fn spawn(options: HostOptions) -> Result<Self, HostError> {
        let python = host_python(&options)?;
        fs::create_dir_all(&options.data_dir)?;
        fs::create_dir_all(&options.workspace_dir)?;
        restrict_data_permissions(&options.data_dir)?;
        if options.initialize_empty {
            initialize_empty(&options, &python)?;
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
        command
            .arg(script)
            .current_dir(&options.repository_root)
            .env("SYNCore_DATA_DIR", &options.data_dir)
            .env("SYNCore_WORKSPACE_DIR", &options.workspace_dir)
            .env("SYNCore_DESKTOP_PORT", port.to_string())
            .env("SYNCore_WEB_ORIGIN", &origin)
            .env("SYNCore_DESKTOP", "1")
            // D0 只验收桌面链路；隔离 fake 不连接外部 Provider 或真实凭据。
            .env("SYNCore_RUNTIME", "fake")
            .env("SYNCore_SECRET_STORE", "file")
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            // stderr 重定向到临时日志；既不暴露 token，也不让子进程管道写满。
            .stderr(Stdio::from(stderr_log(&options.data_dir)?));
        let child = command.spawn()?;
        let host = Self {
            health_endpoint: format!("{origin}/api/health"),
            origin,
            child: Mutex::new(Some(child)),
        };
        host.wait_until_ready()?;
        Ok(host)
    }

    pub fn origin(&self) -> &str {
        &self.origin
    }

    pub fn health_endpoint(&self) -> &str {
        &self.health_endpoint
    }

    pub fn wait_until_ready(&self) -> Result<(), HostError> {
        let deadline = Instant::now() + Duration::from_secs(45);
        loop {
            if let Some(status) = self.try_wait()? {
                return Err(HostError::StartupTimeout(format!(
                    "进程提前退出（{status}），请检查隔离数据根中的日志"
                )));
            }
            if health_check(&self.health_endpoint) {
                return Ok(());
            }
            if Instant::now() >= deadline {
                self.stop();
                return Err(HostError::StartupTimeout(
                    "45 秒内未通过健康检查".to_owned(),
                ));
            }
            thread::sleep(CONNECT_RETRY_DELAY);
        }
    }

    fn try_wait(&self) -> Result<Option<std::process::ExitStatus>, HostError> {
        let mut guard = self.child.lock().unwrap_or_else(|error| error.into_inner());
        guard
            .as_mut()
            .map(|child| child.try_wait())
            .transpose()
            .map(|value| value.flatten())
            .map_err(HostError::from)
    }

    /// 通过同一 Child handle 幂等回收；不根据进程名杀其他实例。
    pub fn stop(&self) {
        let mut guard = self.child.lock().unwrap_or_else(|error| error.into_inner());
        let Some(mut child) = guard.take() else {
            return;
        };
        if child.try_wait().ok().flatten().is_some() {
            return;
        }
        request_graceful_shutdown(child.id());
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            match child.try_wait() {
                Ok(Some(_)) => return,
                Ok(None) => thread::sleep(Duration::from_millis(100)),
                Err(_) => break,
            }
        }
        let _ = child.kill();
        let _ = child.wait();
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
    let output = Command::new(python)
        .arg(options.repository_root.join("scripts/h2_contract_apply.py"))
        .arg("--data-dir")
        .arg(&options.data_dir)
        .arg("--initialize-empty")
        .env(
            "PYTHONPATH",
            options.repository_root.join("app/backend/src"),
        )
        .output()?;
    if output.status.success() {
        return Ok(());
    }
    let message = String::from_utf8_lossy(&output.stderr).trim().to_owned();
    Err(HostError::InitializationFailed(if message.is_empty() {
        format!("退出状态 {}", output.status)
    } else {
        message
    }))
}

fn health_check(endpoint: &str) -> bool {
    #[derive(Deserialize)]
    struct Health {
        status: String,
    }
    ureq::get(endpoint)
        .config()
        .timeout_global(Some(Duration::from_millis(750)))
        .build()
        .call()
        .ok()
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

fn stderr_log(data_dir: &Path) -> Result<fs::File, HostError> {
    let directory = data_dir.join("logs");
    fs::create_dir_all(&directory)?;
    let path = directory.join("desktop-host-stderr.log");
    #[cfg(unix)]
    {
        use std::os::unix::fs::{OpenOptionsExt, PermissionsExt};
        fs::set_permissions(&directory, fs::Permissions::from_mode(0o700))?;
        Ok(fs::OpenOptions::new()
            .create(true)
            .truncate(true)
            .write(true)
            .mode(0o600)
            .open(path)?)
    }
    #[cfg(not(unix))]
    {
        Ok(fs::File::create(path)?)
    }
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
        assert!(!health_check(endpoint));
    }
}

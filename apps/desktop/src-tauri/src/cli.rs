use std::{ffi::OsString, path::PathBuf};

#[derive(Clone, Debug, Eq, PartialEq)]
pub struct LaunchOptions {
    pub repository_root: PathBuf,
    pub data_dir: PathBuf,
    pub workspace_dir: PathBuf,
    pub python: Option<OsString>,
    pub initialize_empty: bool,
}

impl LaunchOptions {
    /// 显式数据根避免 PoC 读写真实用户数据；所有 secret 只经环境传递。
    pub fn parse(arguments: impl IntoIterator<Item = OsString>) -> Result<Self, String> {
        let mut repository_root = None;
        let mut data_dir = None;
        let mut workspace_dir = None;
        let mut python = None;
        let mut initialize_empty = false;
        let mut arguments = arguments.into_iter();
        while let Some(argument) = arguments.next() {
            let flag = argument
                .to_str()
                .ok_or_else(|| "参数必须使用 UTF-8".to_owned())?;
            match flag {
                "--repo" => repository_root = Some(next_path(&mut arguments, flag)?),
                "--data-dir" => data_dir = Some(next_path(&mut arguments, flag)?),
                "--workspace-dir" => workspace_dir = Some(next_path(&mut arguments, flag)?),
                "--python" => {
                    python = Some(arguments.next().ok_or_else(|| format!("{flag} 缺少路径"))?)
                }
                "--initialize-empty" => initialize_empty = true,
                "--help" | "-h" => return Err(Self::usage()),
                _ => return Err(format!("未知参数 {flag}\n{}", Self::usage())),
            }
        }
        let repository_root = repository_root
            .or_else(|| std::env::var_os("YUNLINGXI_REPO").map(PathBuf::from))
            .unwrap_or_else(|| PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../.."));
        let repository_root = repository_root
            .canonicalize()
            .map_err(|error| format!("仓库路径不可用：{error}"))?;
        let data_dir = data_dir
            .or_else(|| std::env::var_os("YUNLINGXI_DATA_DIR").map(PathBuf::from))
            .ok_or_else(|| format!("必须指定隔离数据根 --data-dir\n{}", Self::usage()))?;
        if data_dir.as_os_str().is_empty() || !data_dir.is_absolute() {
            return Err("--data-dir 必须是非空绝对路径".to_owned());
        }
        let workspace_dir = workspace_dir
            .or_else(|| std::env::var_os("YUNLINGXI_WORKSPACE_DIR").map(PathBuf::from))
            .unwrap_or_else(|| data_dir.join("workspace"));
        if !workspace_dir.is_absolute() {
            return Err("--workspace-dir 必须是绝对路径".to_owned());
        }
        if workspace_dir == data_dir {
            return Err("workspace 目录不能与数据根相同".to_owned());
        }
        Ok(Self {
            repository_root,
            data_dir,
            workspace_dir,
            python,
            initialize_empty,
        })
    }

    fn usage() -> String {
        "用法：yunlingxi-desktop --data-dir <绝对隔离目录> [--repo <仓库>] [--workspace-dir <目录>] [--python <解释器>] [--initialize-empty]".to_owned()
    }
}

fn next_path(
    arguments: &mut impl Iterator<Item = OsString>,
    flag: &str,
) -> Result<PathBuf, String> {
    let value = arguments.next().ok_or_else(|| format!("{flag} 缺少路径"))?;
    if value.is_empty() {
        return Err(format!("{flag} 路径不能为空"));
    }
    Ok(PathBuf::from(value))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn args(values: &[&str]) -> Vec<OsString> {
        values.iter().map(OsString::from).collect()
    }

    #[test]
    fn requires_explicit_data_dir() {
        let error = LaunchOptions::parse(args(&[])).unwrap_err();
        assert!(error.contains("--data-dir"));
    }

    #[test]
    fn accepts_isolated_absolute_directories() {
        let directory = tempfile::tempdir().unwrap();
        let options = LaunchOptions::parse(args(&[
            "--repo",
            directory.path().to_str().unwrap(),
            "--data-dir",
            directory.path().join("data").to_str().unwrap(),
        ]))
        .unwrap();
        assert_eq!(options.workspace_dir, options.data_dir.join("workspace"));
    }

    #[test]
    fn rejects_relative_data_dir_and_shared_workspace() {
        let error = LaunchOptions::parse(args(&["--data-dir", "relative"])).unwrap_err();
        assert!(error.contains("绝对路径"));
        let directory = tempfile::tempdir().unwrap();
        let path = directory.path().to_str().unwrap();
        let error = LaunchOptions::parse(args(&[
            "--repo",
            path,
            "--data-dir",
            path,
            "--workspace-dir",
            path,
        ]))
        .unwrap_err();
        assert!(error.contains("不能与数据根相同"));
    }
}

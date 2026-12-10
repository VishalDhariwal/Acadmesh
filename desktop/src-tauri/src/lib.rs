use serde::Serialize;
use std::io::{Read, Write};
use std::net::{TcpListener, TcpStream};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::menu::{Menu, MenuItem};
use tauri::tray::TrayIconBuilder;
use tauri::{AppHandle, Manager, RunEvent, State};

#[derive(Debug, Clone, Serialize)]
#[serde(rename_all = "camelCase")]
pub struct DesktopRuntimeInfo {
    pub is_desktop: bool,
    pub sidecar_url: String,
    pub mcp_http_url: String,
    pub kb_dir: String,
    pub model_cache_dir: String,
    pub sidecar_running: bool,
    pub sidecar_mode: String,
    pub last_error: Option<String>,
}

struct SidecarState {
    child: Mutex<Option<Child>>,
    info: Mutex<DesktopRuntimeInfo>,
}

fn allocate_loopback_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .and_then(|listener| listener.local_addr())
        .map(|addr| addr.port())
        .unwrap_or(8765)
}

fn probe_health(port: u16) -> bool {
    let addr = format!("127.0.0.1:{port}");
    if let Ok(mut stream) = TcpStream::connect_timeout(
        &addr.parse().expect("valid loopback addr"),
        Duration::from_millis(400),
    ) {
        let _ = stream.set_read_timeout(Some(Duration::from_millis(600)));
        let req = format!("GET /health HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nConnection: close\r\n\r\n");
        if stream.write_all(req.as_bytes()).is_ok() {
            let mut buf = [0u8; 256];
            if let Ok(n) = stream.read(&mut buf) {
                let text = String::from_utf8_lossy(&buf[..n]);
                return text.contains("200 OK");
            }
        }
    }
    false
}

fn resolve_bundled_sidecar() -> Option<PathBuf> {
    let exe = std::env::current_exe().ok()?;
    let exe_dir = exe.parent()?;
    let candidate_names = if cfg!(target_os = "windows") {
        vec!["studyos-sidecar.exe"]
    } else {
        vec!["studyos-sidecar"]
    };
    for name in candidate_names {
        let direct = exe_dir.join(name);
        if direct.is_file() {
            return Some(direct);
        }
        let res_bin = exe_dir.join("../Resources/binaries").join(name);
        if res_bin.is_file() {
            return Some(res_bin);
        }
    }
    None
}

fn resolve_dev_backend_dir() -> Option<PathBuf> {
    if let Ok(explicit) = std::env::var("STUDYOS_BACKEND_DIR") {
        let p = PathBuf::from(explicit);
        if p.is_dir() {
            return Some(p);
        }
    }
    let manifest_dir = Path::new(env!("CARGO_MANIFEST_DIR"));
    let dev_backend = manifest_dir.join("../../backend");
    if dev_backend.is_dir() {
        return dev_backend.canonicalize().ok();
    }
    None
}

fn spawn_sidecar_process(
    port: u16,
    kb_dir: &Path,
    model_cache_dir: &Path,
) -> Result<(Child, String), String> {
    let mut cmd = if let Some(bin_path) = resolve_bundled_sidecar() {
        let mut c = Command::new(bin_path);
        c.args(["local-serve", "--host", "127.0.0.1", "--port", &port.to_string()]);
        (c, "bundled_sidecar".to_string())
    } else {
        let backend_dir = resolve_dev_backend_dir().ok_or_else(|| {
            "Bundled studyos-sidecar binary not found and dev backend/ directory missing."
                .to_string()
        })?;
        let venv_python = if cfg!(target_os = "windows") {
            backend_dir.join(".venv/Scripts/python.exe")
        } else {
            backend_dir.join(".venv/bin/python3")
        };
        let python_bin = if venv_python.is_file() {
            venv_python
        } else {
            PathBuf::from(if cfg!(target_os = "windows") { "python" } else { "python3" })
        };
        let mut c = Command::new(python_bin);
        c.current_dir(&backend_dir);
        c.args([
            "-m",
            "app.cli",
            "local-serve",
            "--host",
            "127.0.0.1",
            "--port",
            &port.to_string(),
        ]);
        (c, "dev_python".to_string())
    };

    cmd.0
        .env("STUDYOS_LOCAL_KB_DIR", kb_dir)
        .env("MODEL_CACHE_DIR", model_cache_dir)
        .env("EMBEDDING_PROVIDER", "onnx")
        .env("DESKTOP_RUNTIME", "true")
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null());

    let child = cmd
        .0
        .spawn()
        .map_err(|err| format!("Failed to spawn StudyOS sidecar ({}): {err}", cmd.1))?;

    let deadline = Instant::now() + Duration::from_secs(12);
    while Instant::now() < deadline {
        if probe_health(port) {
            return Ok((child, cmd.1));
        }
        std::thread::sleep(Duration::from_millis(200));
    }

    Ok((child, cmd.1))
}

fn stop_sidecar_child(state: &SidecarState) {
    if let Ok(mut guard) = state.child.lock() {
        if let Some(mut child) = guard.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
    if let Ok(mut info) = state.info.lock() {
        info.sidecar_running = false;
    }
}

fn start_or_restart_sidecar(app: &AppHandle, state: &SidecarState) -> DesktopRuntimeInfo {
    stop_sidecar_child(state);

    let data_dir = app
        .path()
        .app_local_data_dir()
        .unwrap_or_else(|_| PathBuf::from(".studyos_desktop"));
    let kb_dir = data_dir.join("local_kb");
    let model_cache_dir = data_dir.join("models");
    let _ = std::fs::create_dir_all(&kb_dir);
    let _ = std::fs::create_dir_all(&model_cache_dir);

    let port = allocate_loopback_port();
    let sidecar_url = format!("http://127.0.0.1:{port}");
    let mcp_http_url = format!("{sidecar_url}/mcp");

    let mut running = false;
    let mut mode = "uninitialized".to_string();
    let mut last_error = None;

    match spawn_sidecar_process(port, &kb_dir, &model_cache_dir) {
        Ok((child, m)) => {
            running = probe_health(port);
            mode = m;
            if let Ok(mut guard) = state.child.lock() {
                *guard = Some(child);
            }
        }
        Err(err) => {
            last_error = Some(err);
        }
    }

    let snapshot = DesktopRuntimeInfo {
        is_desktop: true,
        sidecar_url,
        mcp_http_url,
        kb_dir: kb_dir.to_string_lossy().to_string(),
        model_cache_dir: model_cache_dir.to_string_lossy().to_string(),
        sidecar_running: running,
        sidecar_mode: mode,
        last_error,
    };

    if let Ok(mut info) = state.info.lock() {
        *info = snapshot.clone();
    }
    snapshot
}

#[tauri::command]
fn get_desktop_runtime_info(state: State<'_, Arc<SidecarState>>) -> DesktopRuntimeInfo {
    state
        .info
        .lock()
        .map(|g| g.clone())
        .unwrap_or(DesktopRuntimeInfo {
            is_desktop: true,
            sidecar_url: "http://127.0.0.1:8765".to_string(),
            mcp_http_url: "http://127.0.0.1:8765/mcp".to_string(),
            kb_dir: String::new(),
            model_cache_dir: String::new(),
            sidecar_running: false,
            sidecar_mode: "error".to_string(),
            last_error: Some("Lock poisoned".to_string()),
        })
}

#[tauri::command]
fn restart_sidecar(app: AppHandle, state: State<'_, Arc<SidecarState>>) -> DesktopRuntimeInfo {
    start_or_restart_sidecar(&app, &state)
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let shared_state = Arc::new(SidecarState {
        child: Mutex::new(None),
        info: Mutex::new(DesktopRuntimeInfo {
            is_desktop: true,
            sidecar_url: "http://127.0.0.1:8765".to_string(),
            mcp_http_url: "http://127.0.0.1:8765/mcp".to_string(),
            kb_dir: String::new(),
            model_cache_dir: String::new(),
            sidecar_running: false,
            sidecar_mode: "starting".to_string(),
            last_error: None,
        }),
    });

    let state_for_app = Arc::clone(&shared_state);

    let app = tauri::Builder::default()
        .manage(Arc::clone(&shared_state))
        .invoke_handler(tauri::generate_handler![
            get_desktop_runtime_info,
            restart_sidecar
        ])
        .setup(move |app| {
            let info = start_or_restart_sidecar(app.handle(), &state_for_app);
            if let Some(window) = app.get_webview_window("main") {
                if let Ok(json_str) = serde_json::to_string(&info) {
                    let _ = window.eval(format!(
                        "window.__STUDYOS_DESKTOP__ = {json_str}; \
                         window.dispatchEvent(new CustomEvent('studyos:desktop-ready', {{ detail: {json_str} }}));"
                    ));
                }
            }

            let show_item = MenuItem::with_id(app, "show", "Open StudyOS", true, None::<&str>)?;
            let restart_item =
                MenuItem::with_id(app, "restart", "Restart Local MCP Sidecar", true, None::<&str>)?;
            let quit_item = MenuItem::with_id(app, "quit", "Quit StudyOS", true, None::<&str>)?;
            let menu = Menu::with_items(app, &[&show_item, &restart_item, &quit_item])?;

            let _tray = TrayIconBuilder::new()
                .menu(&menu)
                .tooltip("StudyOS Desktop — Local Academic Knowledge")
                .on_menu_event(|app_handle, event| match event.id.as_ref() {
                    "show" => {
                        if let Some(win) = app_handle.get_webview_window("main") {
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                    "restart" => {
                        let st: State<'_, Arc<SidecarState>> = app_handle.state();
                        let _ = start_or_restart_sidecar(app_handle, &st);
                    }
                    "quit" => {
                        app_handle.exit(0);
                    }
                    _ => {}
                })
                .build(app)?;

            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error building StudyOS Desktop Tauri application");

    app.run(move |_app_handle, event| {
        if matches!(event, RunEvent::Exit) {
            stop_sidecar_child(&shared_state);
        }
    });
}

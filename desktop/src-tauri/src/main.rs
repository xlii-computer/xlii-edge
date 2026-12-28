// The xlii desktop face — a logic-free Tauri host over the face server.
//
// Responsibilities (and NOTHING else — the brain stays kernel-side; the UI is
// xlii/face_assets, the same page the browser gets):
//   1. spawn the DEV-MODE sidecar: `xlii serve --face --handshake` resolved
//      from PATH, cwd = wherever this app was launched (`xlii code --tauri`
//      positions that at the project root);
//   2. read its one-line JSON handshake ({port, token, …}) from stdout;
//   3. navigate the webview to the live face URL so HTML/JS always match the
//      Python package (frozen frontendDist assets go stale across builds);
//   4. kill the sidecar when the app exits (stdin-close in the sidecar is the
//      backstop for a SIGKILL'd host).
//
// The face in the tray (proposals/mojo-at-hand.md Q2; owner 2026-11-23: "make
// the menu xlii-desktop close to tray too. and we will just use '/exit' or
// '/quit' to truly end a session"): the window's close hides it instead of
// quitting — every launch, `--no-tray` opts out; `--hidden` starts hidden; the sidecar's later stdout lines
// `{"host":"show"}` (the Mojo box's Show xlii, through the face's door) bring
// it back, and when the sidecar ends (Exit, /exit, the tray's Quit xlii) the
// app ends with it.
//
// A frozen-binary sidecar (externalBin) is the DISTRIBUTION story, deferred —
// see proposals/tauri-shell.md T0 for the proven freeze.

#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::sync::Mutex;

use tauri::Manager;
use tauri_plugin_shell::process::{CommandChild, CommandEvent};
use tauri_plugin_shell::ShellExt;

#[derive(Clone, Default, serde::Serialize, serde::Deserialize)]
struct Handshake {
    port: u16,
    token: String,
    version: String,
    #[serde(default)]
    protocol: String,
}

#[derive(Default)]
struct SidecarState {
    handshake: Mutex<Option<Handshake>>,
    error: Mutex<Option<String>>,
    child: Mutex<Option<CommandChild>>,
    closing: Mutex<bool>,
    splash: Mutex<Option<Splash>>,
    /// The face lives in the tray (Q2) — the default; `--no-tray` turns it off.
    tray: bool,
    /// Started `--hidden`: the window is not shown at start.
    hidden: bool,
}

/// Close hides, the face runs on — unless `--no-tray` (`--tray` is accepted
/// and changes nothing).
fn tray_mode<I: IntoIterator<Item = String>>(args: I) -> bool {
    !args.into_iter().skip(1).any(|a| a == "--no-tray")
}

/// `--hidden` (`xlii code --tauri --hidden`): start with the window hidden.
fn start_hidden<I: IntoIterator<Item = String>>(args: I) -> bool {
    args.into_iter().skip(1).any(|a| a == "--hidden")
}

/// The word in a sidecar stdout line after the handshake (`{"host":"show"}`).
fn host_word(line: &str) -> Option<String> {
    let v: serde_json::Value = serde_json::from_str(line.trim()).ok()?;
    v.get("host")?.as_str().map(|s| s.to_string())
}

fn show_main(app: &tauri::AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
    }
}

/// The launch splash (owner, 2026-10-01): a random image from the owner's
/// splash folder (`<config>/splash/`, the folder the face server seeds with the
/// shipped set) — or, since seat-look L4, one of the cast: a roster seat's own
/// talk image (`~/.xlii/agents/<seat>/look/talk.*`), named `look:<seat>`, which
/// the face's curtain shows from the seat's `/look/<seat>/talk` route. Picked
/// ONCE at startup so the boot page shows it during the sidecar wait and the
/// face's curtain shows the same one (`?splash=<name>`). An emptied splash
/// folder is the owner's "no image": the cast never overrides it.
#[derive(Clone, serde::Serialize)]
struct Splash {
    name: String,
    data_url: String,
}

const LOOK_PREFIX: &str = "look:";
const SPLASH_MAX_BYTES: u64 = 8 * 1024 * 1024;

/// `~/.xlii/agents/<slug>/` — the same slug rule as xlii.project_paths.agent_home:
/// lower-case, anything but a letter, digit, `-` or `_` becomes `-`.
fn agent_home(seat: &str) -> Option<std::path::PathBuf> {
    let home = std::env::var("HOME").ok()?;
    let slug: String = seat
        .trim()
        .to_lowercase()
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || c == '-' || c == '_' {
                c
            } else {
                '-'
            }
        })
        .collect();
    let slug = if slug.is_empty() {
        "agent".to_string()
    } else {
        slug
    };
    Some(
        std::path::PathBuf::from(home)
            .join(".xlii")
            .join("agents")
            .join(slug),
    )
}

/// A seat's talk image, chosen the way the face's `/look/<seat>/talk` route
/// chooses it (seat_look._role_files): the first `talk.*` regular file in name
/// order, the prefix case-sensitive, any extension. The desktop then shows it
/// only when it can name the type (png, jpg, jpeg, webp, gif) and it fits its
/// own data-URL bound (8 MB) — otherwise the seat is skipped, never the next
/// file, so the two sides never name different pictures.
fn seat_talk_image(seat: &str) -> Option<std::path::PathBuf> {
    let dir = agent_home(seat)?.join("look");
    let mut found: Vec<std::path::PathBuf> = std::fs::read_dir(&dir)
        .ok()?
        .filter_map(|e| e.ok())
        .map(|e| e.path())
        .filter(|p| p.is_file())
        .filter(|p| {
            p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.starts_with("talk."))
        })
        .collect();
    found.sort();
    let path = found.into_iter().next()?;
    let name = path.file_name().and_then(|n| n.to_str())?;
    image_mime(name)?;
    if std::fs::metadata(&path).ok()?.len() > SPLASH_MAX_BYTES {
        return None;
    }
    Some(path)
}

/// A seat or persona name the kernel takes (persona._VALID_NAME:
/// `^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$`).
fn valid_name(name: &str) -> bool {
    let mut chars = name.chars();
    let first_ok = chars
        .next()
        .map(|c| c.is_ascii_alphanumeric())
        .unwrap_or(false);
    first_ok
        && name.len() <= 64
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '.' || c == '-')
}

fn reserved_seat_name(name: &str) -> bool {
    let low = name.trim().to_ascii_lowercase();
    matches!(low.as_str(), "default" | "mojo" | "home" | "cos") || low.ends_with("__lend")
}

/// The roster's seat names (`<config>/roster.json`), sorted — taken the way the
/// kernel takes the roster (xlii.roster.validate): ALL or nothing. The kernel
/// refuses a whole document over one bad seat, and then the face has no cast
/// at all; so does the picker, on the checks it can mirror — the version, a
/// seats object, every name valid and not reserved, every seat an object with
/// a valid persona, `hire` read|write, `cap` worker|operator, and no persona
/// bound twice. A roster the kernel refuses for a reason the picker cannot see
/// (a brain spec, an overlay preset) is the house broken, not a splash.
fn roster_seats() -> Vec<String> {
    let Some(path) = config_dir().map(|d| d.join("roster.json")) else {
        return Vec::new();
    };
    let Ok(text) = std::fs::read_to_string(&path) else {
        return Vec::new();
    };
    let Ok(value) = serde_json::from_str::<serde_json::Value>(&text) else {
        return Vec::new();
    };
    if value.get("v").and_then(|v| v.as_i64()) != Some(1) {
        return Vec::new();
    }
    let Some(seats) = value.get("seats").and_then(|s| s.as_object()) else {
        return Vec::new();
    };
    let mut names: Vec<String> = Vec::new();
    let mut personas: Vec<String> = Vec::new();
    for (name, raw) in seats {
        let name = name.trim();
        if !valid_name(name) || reserved_seat_name(name) {
            return Vec::new();
        }
        let Some(obj) = raw.as_object() else {
            return Vec::new();
        };
        let persona = obj
            .get("persona")
            .and_then(|p| p.as_str())
            .map(str::trim)
            .filter(|p| !p.is_empty())
            .unwrap_or(name)
            .to_string();
        if !valid_name(&persona) || personas.contains(&persona) {
            return Vec::new();
        }
        let hire = obj
            .get("hire")
            .and_then(|h| h.as_str())
            .map(str::trim)
            .filter(|h| !h.is_empty())
            .unwrap_or("read");
        let cap = obj
            .get("cap")
            .and_then(|c| c.as_str())
            .map(str::trim)
            .filter(|c| !c.is_empty())
            .unwrap_or("worker");
        if !matches!(hire, "read" | "write") || !matches!(cap, "worker" | "operator") {
            return Vec::new();
        }
        personas.push(persona);
        names.push(name.to_string());
    }
    names.sort();
    names
}

/// `(look:<seat>, the talk file)` for every roster seat with a talk image. A
/// name with `..` is on the roster but has no look folder the face will serve
/// (seat_look.valid_seat_name), so it is skipped the way the face skips it.
fn cast_candidates() -> Vec<(String, std::path::PathBuf)> {
    roster_seats()
        .into_iter()
        .filter(|seat| !seat.contains(".."))
        .filter_map(|seat| seat_talk_image(&seat).map(|p| (format!("{LOOK_PREFIX}{seat}"), p)))
        .collect()
}

fn config_dir() -> Option<std::path::PathBuf> {
    // same rule as xlii.config.global_config_dir: XLII_CONFIG_DIR, else ~/.config/xlii
    if let Ok(v) = std::env::var("XLII_CONFIG_DIR") {
        if !v.is_empty() {
            return Some(std::path::PathBuf::from(v));
        }
    }
    let home = std::env::var("HOME").ok()?;
    Some(std::path::PathBuf::from(home).join(".config").join("xlii"))
}

fn plain_image_name(name: &str) -> bool {
    let mut chars = name.chars();
    let first_ok = chars
        .next()
        .map(|c| c.is_ascii_alphanumeric())
        .unwrap_or(false);
    first_ok
        && name.len() <= 81
        && name
            .chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '.' || c == '_' || c == '-')
}

fn image_mime(name: &str) -> Option<&'static str> {
    let lower = name.to_ascii_lowercase();
    if lower.ends_with(".png") {
        Some("image/png")
    } else if lower.ends_with(".jpg") || lower.ends_with(".jpeg") {
        Some("image/jpeg")
    } else if lower.ends_with(".webp") {
        Some("image/webp")
    } else if lower.ends_with(".gif") {
        Some("image/gif")
    } else {
        None
    }
}

fn base64(bytes: &[u8]) -> String {
    const T: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let b = [
            chunk[0],
            *chunk.get(1).unwrap_or(&0),
            *chunk.get(2).unwrap_or(&0),
        ];
        let n = ((b[0] as u32) << 16) | ((b[1] as u32) << 8) | (b[2] as u32);
        out.push(T[(n >> 18) as usize & 63] as char);
        out.push(T[(n >> 12) as usize & 63] as char);
        out.push(if chunk.len() > 1 {
            T[(n >> 6) as usize & 63] as char
        } else {
            '='
        });
        out.push(if chunk.len() > 2 {
            T[n as usize & 63] as char
        } else {
            '='
        });
    }
    out
}

fn pick_splash() -> Option<Splash> {
    let dir = config_dir()?.join("splash");
    let mut names: Vec<String> = std::fs::read_dir(&dir)
        .ok()?
        .filter_map(|e| e.ok())
        .filter(|e| e.path().is_file())
        .filter_map(|e| e.file_name().to_str().map(|s| s.to_string()))
        .filter(|n| plain_image_name(n) && image_mime(n).is_some())
        .collect();
    if names.is_empty() {
        return None; // an emptied folder: the owner's "no image" — the cast never overrides it
    }
    names.sort();
    // the rotation: the folder's files, then the cast (a seat's own talk image)
    let mut candidates: Vec<(String, std::path::PathBuf)> =
        names.iter().map(|n| (n.clone(), dir.join(n))).collect();
    candidates.extend(cast_candidates());
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .ok()?
        .subsec_nanos() as usize;
    let (name, path) = candidates[nanos % candidates.len()].clone();
    if std::fs::metadata(&path).ok()?.len() > SPLASH_MAX_BYTES {
        return None;
    }
    let bytes = std::fs::read(&path).ok()?;
    let file_name = path.file_name().and_then(|n| n.to_str())?.to_string();
    let mime = image_mime(&file_name)?;
    Some(Splash {
        data_url: format!("data:{mime};base64,{}", base64(&bytes)),
        name,
    })
}

/// The boot page shows the splash during the sidecar wait.
#[tauri::command]
fn splash(state: tauri::State<'_, SidecarState>) -> Option<Splash> {
    state.splash.lock().unwrap().clone()
}

/// Webview polls this until the sidecar's handshake line has arrived
/// (fallback if navigate to the live URL failed).
#[tauri::command]
fn handshake(state: tauri::State<'_, SidecarState>) -> Option<Handshake> {
    state.handshake.lock().unwrap().clone()
}

/// Set when the sidecar could not be spawned (e.g. xlii not on PATH) — the
/// page shows the dry message instead of retrying forever.
#[tauri::command]
fn spawn_error(state: tauri::State<'_, SidecarState>) -> Option<String> {
    state.error.lock().unwrap().clone()
}

/// Face calls this after a successful graceful exit (or when giving up) so the
/// next `window.close()` is not intercepted by CloseRequested → /exit again.
#[tauri::command]
fn prepare_close(state: tauri::State<'_, SidecarState>) {
    *state.closing.lock().unwrap() = true;
}

/// The face's ✕ asks this first: in tray mode the window hides (true) and the
/// face keeps running; otherwise false and the face exits as before.
#[tauri::command]
fn hide_to_tray(window: tauri::WebviewWindow, state: tauri::State<'_, SidecarState>) -> bool {
    if !state.tray {
        return false;
    }
    window.hide().is_ok()
}

fn main() {
    tauri::Builder::default()
        .plugin(tauri_plugin_shell::init())
        .manage(SidecarState {
            tray: tray_mode(std::env::args()),
            hidden: start_hidden(std::env::args()),
            ..Default::default()
        })
        .setup(|app| {
            *app.state::<SidecarState>().splash.lock().unwrap() = pick_splash();
            // The window is created hidden (tauri.conf.json): shown now unless
            // this app was started `--hidden`.
            if !app.state::<SidecarState>().hidden {
                show_main(app.handle());
            }
            let cmd = app
                .shell()
                .command("xlii")
                .args(["serve", "--face", "--handshake"]);
            match cmd.spawn() {
                Ok((mut rx, child)) => {
                    *app.state::<SidecarState>().child.lock().unwrap() = Some(child);
                    let handle = app.handle().clone();
                    tauri::async_runtime::spawn(async move {
                        let mut last_err = String::new();
                        while let Some(event) = rx.recv().await {
                            match event {
                                CommandEvent::Stderr(line) => {
                                    let text = String::from_utf8_lossy(&line);
                                    eprintln!("sidecar: {text}");
                                    let t = text.trim();
                                    if !t.is_empty() {
                                        last_err = t.to_string();
                                    }
                                }
                                CommandEvent::Stdout(line) => {
                                    let text = String::from_utf8_lossy(&line);
                                    let shook = handle
                                        .state::<SidecarState>()
                                        .handshake
                                        .lock()
                                        .unwrap()
                                        .is_some();
                                    if shook {
                                        // After the handshake: the face's word to its host.
                                        match host_word(&text).as_deref() {
                                            Some("show") => show_main(&handle),
                                            Some(other) => eprintln!("sidecar: unknown host word {other}"),
                                            None => eprintln!("sidecar: stdout: {}", text.trim()),
                                        }
                                        continue;
                                    }
                                    if let Ok(v) = serde_json::from_str::<serde_json::Value>(&text)
                                    {
                                        if v.get("shown").and_then(|b| b.as_bool()) == Some(true) {
                                            // A face was already open: it is in front now
                                            // (its own window, through the door), so this
                                            // second app has nothing to show.
                                            handle.exit(0);
                                            break;
                                        }
                                        if let Some(err) =
                                            v.get("error").and_then(|e| e.as_str())
                                        {
                                            *handle
                                                .state::<SidecarState>()
                                                .error
                                                .lock()
                                                .unwrap() = Some(err.to_string());
                                            break;
                                        }
                                    }
                                    match serde_json::from_str::<Handshake>(&text) {
                                        Ok(hs) => {
                                            // the face's curtain shows the boot page's pick
                                            let splash_q = handle
                                                .state::<SidecarState>()
                                                .splash
                                                .lock()
                                                .unwrap()
                                                .as_ref()
                                                .map(|s| format!("&splash={}", s.name))
                                                .unwrap_or_default();
                                            let face_url = format!(
                                                "http://127.0.0.1:{}/?token={}{}",
                                                hs.port, hs.token, splash_q
                                            );
                                            *handle
                                                .state::<SidecarState>()
                                                .handshake
                                                .lock()
                                                .unwrap() = Some(hs);
                                            // Live face assets from the Python
                                            // package — not the copy frozen into
                                            // this binary at cargo build time.
                                            if let Some(win) = handle.get_webview_window("main") {
                                                match face_url.parse::<url::Url>() {
                                                    Ok(u) => {
                                                        if let Err(e) = win.navigate(u) {
                                                            eprintln!(
                                                                "sidecar: navigate to live face failed: {e}"
                                                            );
                                                        }
                                                    }
                                                    Err(e) => eprintln!(
                                                        "sidecar: bad face url {face_url}: {e}"
                                                    ),
                                                }
                                            }
                                            // keep reading: later lines are host words (Q2)
                                        }
                                        Err(err) => eprintln!(
                                            "sidecar: non-handshake stdout line ({err}): {text}"
                                        ),
                                    }
                                }
                                CommandEvent::Terminated(_) => {
                                    let hs = handle
                                        .state::<SidecarState>()
                                        .handshake
                                        .lock()
                                        .unwrap()
                                        .is_some();
                                    let already = handle
                                        .state::<SidecarState>()
                                        .error
                                        .lock()
                                        .unwrap()
                                        .is_some();
                                    if hs && handle.state::<SidecarState>().tray {
                                        // The face ended (Exit, /exit, Quit xlii): a tray
                                        // app has nothing left to show.
                                        handle.exit(0);
                                        break;
                                    }
                                    if !hs && !already {
                                        let msg = if last_err.is_empty() {
                                            "xlii serve --face exited before handshake".to_string()
                                        } else {
                                            last_err.clone()
                                        };
                                        *handle
                                            .state::<SidecarState>()
                                            .error
                                            .lock()
                                            .unwrap() = Some(msg);
                                    }
                                    break;
                                }
                                CommandEvent::Error(err) => {
                                    eprintln!("sidecar: {err}");
                                    last_err = err;
                                }
                                _ => {}
                            }
                        }
                    });
                }
                Err(err) => {
                    *app.state::<SidecarState>().error.lock().unwrap() =
                        Some(format!("could not start xlii (is it on PATH?): {err}"));
                }
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            handshake,
            spawn_error,
            prepare_close,
            hide_to_tray,
            splash
        ])
        .build(tauri::generate_context!())
        .expect("error while building tauri application")
        .run(|app, event| match event {
            tauri::RunEvent::WindowEvent {
                event: tauri::WindowEvent::CloseRequested { api, .. },
                ..
            } => {
                let state = app.state::<SidecarState>();
                let mut closing = state.closing.lock().unwrap();
                if state.tray && !*closing {
                    // Tray mode: an OS close (Alt+F4) hides, the face runs on.
                    api.prevent_close();
                    if let Some(win) = app.get_webview_window("main") {
                        let _ = win.hide();
                    }
                } else if !*closing {
                    // First OS / chrome close: hold the window and ask the face
                    // to run the same /exit path as the menu. A later close after
                    // prepare_close (session_end) or a second OS close proceeds.
                    *closing = true;
                    api.prevent_close();
                    if let Some(win) = app.get_webview_window("main") {
                        let _ = win.eval(
                            "window.__xliiRequestExit && window.__xliiRequestExit()",
                        );
                    }
                }
            }
            tauri::RunEvent::Exit => {
                if let Some(child) = app
                    .state::<SidecarState>()
                    .child
                    .lock()
                    .unwrap()
                    .take()
                {
                    let _ = child.kill();
                }
            }
            _ => {}
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn hidden_flag_is_tray_mode() {
        let a = |v: &[&str]| v.iter().map(|s| s.to_string()).collect::<Vec<_>>();
        assert!(tray_mode(a(&["xlii-desktop", "--hidden"])));
        assert!(tray_mode(a(&["xlii-desktop", "--tray"])));
        assert!(tray_mode(a(&["xlii-desktop"])));            // the default (owner 2026-11-23)
        assert!(!tray_mode(a(&["xlii-desktop", "--no-tray"])));
        assert!(start_hidden(a(&["xlii-desktop", "--hidden"])));
        assert!(!start_hidden(a(&["xlii-desktop", "--tray"])));
        // the program name itself never counts
        assert!(tray_mode(a(&["--no-tray"])));
    }

    #[test]
    fn host_words_after_the_handshake() {
        assert_eq!(host_word("{\"host\": \"show\"}\n").as_deref(), Some("show"));
        assert_eq!(host_word("{\"port\": 1}"), None);
        assert_eq!(host_word("not json"), None);
    }

    #[test]
    fn base64_matches_the_standard_alphabet() {
        assert_eq!(base64(b""), "");
        assert_eq!(base64(b"f"), "Zg==");
        assert_eq!(base64(b"fo"), "Zm8=");
        assert_eq!(base64(b"foo"), "Zm9v");
        assert_eq!(base64(b"foobar"), "Zm9vYmFy");
    }

    #[test]
    fn only_plain_image_names() {
        assert!(plain_image_name("joker.webp") && image_mime("joker.webp").is_some());
        assert!(
            plain_image_name("my-art_2.PNG") && image_mime("my-art_2.PNG") == Some("image/png")
        );
        assert!(!plain_image_name("../etc/passwd"));
        assert!(!plain_image_name(".hidden.png"));
        assert!(!plain_image_name("a b.png"));
        assert!(image_mime("notes.txt").is_none());
    }

    #[test]
    fn picks_from_the_folder_or_the_cast_or_nothing() {
        let tmp = std::env::temp_dir().join(format!("xlii-splash-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&tmp);
        std::fs::create_dir_all(tmp.join("splash")).unwrap();
        std::env::set_var("XLII_CONFIG_DIR", &tmp);
        std::env::set_var("HOME", &tmp);
        assert!(pick_splash().is_none()); // empty folder → black and loading…
                                          // the cast: a roster seat with a talk image under ~/.xlii/agents/<seat>/look/
        let roster = tmp.join("roster.json");
        let good = br#"{"v": 1, "seats": {"howie": {"name": "howie", "role": "r"}, "doctor": {"persona": "doctor", "hire": "read", "cap": "worker"}}}"#;
        std::fs::write(&roster, good).unwrap();
        let look = tmp.join(".xlii").join("agents").join("howie").join("look");
        std::fs::create_dir_all(&look).unwrap();
        std::fs::write(look.join("talk.webp"), b"RIFF").unwrap();
        std::fs::write(look.join("icon.png"), b"\x89PNG").unwrap(); // an icon alone is not a door
        let doc = tmp.join(".xlii").join("agents").join("doctor").join("look");
        std::fs::create_dir_all(&doc).unwrap();
        std::fs::write(doc.join("icon.png"), b"\x89PNG").unwrap();
        assert_eq!(
            roster_seats(),
            vec!["doctor".to_string(), "howie".to_string()]
        );
        assert_eq!(seat_talk_image("howie").unwrap(), look.join("talk.webp"));
        assert!(seat_talk_image("doctor").is_none());
        assert_eq!(cast_candidates().len(), 1);
        // the roster the way the kernel takes it: all or nothing — one bad seat, no cast
        for bad in [
            br#"{"seats": {"howie": {}}}"#.as_slice(), // no version
            br#"{"v": 2, "seats": {"howie": {}}}"#,    // the wrong version
            br#"{"v": 1, "seats": {"howie": {}, "bad/name": {}}}"#, // an invalid name anywhere
            br#"{"v": 1, "seats": {"howie": {}, "mojo": {}}}"#, // a reserved name
            br#"{"v": 1, "seats": {"howie": {}, "x__lend": {}}}"#, // a lend twin
            br#"{"v": 1, "seats": {"howie": {"hire": "both"}}}"#, // a bad hire
            br#"{"v": 1, "seats": {"howie": {"cap": "owner"}}}"#, // a refused cap
            br#"{"v": 1, "seats": {"howie": {}, "doctor": {"persona": "howie"}}}"#, // a persona bound twice
            br#"{"v": 1, "seats": {"howie": "not an object"}}"#,
        ] {
            std::fs::write(&roster, bad).unwrap();
            assert!(
                roster_seats().is_empty(),
                "{}",
                String::from_utf8_lossy(bad)
            );
        }
        std::fs::write(&roster, good).unwrap();
        // a name with `..` is on the roster, but the face serves it no look: skipped, not refused
        std::fs::write(&roster, br#"{"v": 1, "seats": {"howie": {}, "a..b": {}}}"#).unwrap();
        let ab = tmp.join(".xlii").join("agents").join("a--b").join("look");
        std::fs::create_dir_all(&ab).unwrap();
        std::fs::write(ab.join("talk.png"), b"\x89PNG").unwrap();
        assert_eq!(
            roster_seats(),
            vec!["a..b".to_string(), "howie".to_string()]
        );
        assert_eq!(
            cast_candidates()
                .iter()
                .map(|(n, _)| n.clone())
                .collect::<Vec<_>>(),
            vec!["look:howie".to_string()]
        );
        std::fs::write(&roster, good).unwrap();
        // the file the route serves: the first `talk.*` in name order, the prefix case-sensitive;
        // one the desktop cannot name skips the seat — never the next file
        std::fs::write(look.join("TALK.png"), b"\x89PNG").unwrap(); // not a talk image to the server either
        assert_eq!(seat_talk_image("howie").unwrap(), look.join("talk.webp"));
        std::fs::write(look.join("talk.svg"), b"<svg/>").unwrap(); // sorts first: the server would serve it
        assert!(seat_talk_image("howie").is_none());
        std::fs::remove_file(look.join("talk.svg")).unwrap();
        std::fs::remove_file(look.join("TALK.png")).unwrap();
        assert_eq!(cast_candidates().len(), 1);
        assert!(pick_splash().is_none()); // an EMPTIED folder stays "no image": the cast never overrides it
        std::fs::write(tmp.join("splash").join("one.png"), b"\x89PNG").unwrap();
        std::fs::write(tmp.join("splash").join("skip.txt"), b"x").unwrap();
        let mut seen = std::collections::HashSet::new();
        for _ in 0..200 {
            let s = pick_splash().unwrap();
            if s.name == "look:howie" {
                assert!(s.data_url.starts_with("data:image/webp;base64,")); // the seat's own bytes, its own name
            } else {
                assert_eq!(s.name, "one.png");
                assert!(s.data_url.starts_with("data:image/png;base64,"));
            }
            seen.insert(s.name);
            std::thread::sleep(std::time::Duration::from_micros(7));
        }
        assert!(
            seen.contains("one.png") && seen.contains("look:howie"),
            "both the folder and the cast: {seen:?}"
        );
        // a slug the way the face spells it: "My Seat" lives under my-seat
        assert_eq!(
            agent_home("My Seat").unwrap(),
            tmp.join(".xlii").join("agents").join("my-seat")
        );
        let _ = std::fs::remove_dir_all(&tmp);
    }
}

//! The real computer: UI Automation to see the active window, UI Automation
//! patterns and SendInput to act on it.
//!
//! A port of `desktop/companion/upgrade_companion/windows.py`. What to show
//! from a window is chosen in `crate::screen`, what a name to open means in
//! `crate::opening`, which keys a shortcut presses in `crate::keys`.

use std::collections::HashMap;
use std::os::windows::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::sync::mpsc::{self, RecvTimeoutError};
use std::sync::{Arc, Mutex};
use std::thread::{self, sleep};
use std::time::{Duration, Instant};

use serde_json::Value;
use windows::core::{w, BSTR, PCWSTR, PWSTR};
use windows::Win32::Foundation::{CloseHandle, HWND, POINT, RECT};
use windows::Win32::System::Com::{CoCreateInstance, CLSCTX_INPROC_SERVER};
use windows::Win32::System::Threading::{
    OpenProcess, QueryFullProcessImageNameW, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION,
};
use windows::Win32::System::Variant::{VARIANT, VT_BSTR};
use windows::Win32::UI::Accessibility::{
    CUIAutomation, ExpandCollapseState_Expanded, ExpandCollapseState_LeafNode, IUIAutomation, IUIAutomationCacheRequest,
    IUIAutomationCondition, IUIAutomationElement, IUIAutomationExpandCollapsePattern, IUIAutomationInvokePattern,
    IUIAutomationLegacyIAccessiblePattern, IUIAutomationSelectionItemPattern, IUIAutomationTogglePattern,
    IUIAutomationValuePattern, TreeScope_Descendants, UIA_BoundingRectanglePropertyId, UIA_ControlTypePropertyId,
    UIA_ExpandCollapsePatternId, UIA_HasKeyboardFocusPropertyId, UIA_InvokePatternId, UIA_IsEnabledPropertyId,
    UIA_IsOffscreenPropertyId, UIA_IsPasswordPropertyId, UIA_LegacyIAccessiblePatternId, UIA_NamePropertyId,
    UIA_SelectionItemPatternId, UIA_TogglePatternId, UIA_ValuePatternId, UIA_ValueValuePropertyId,
};
use windows::Win32::UI::Shell::ShellExecuteW;
use windows::Win32::UI::WindowsAndMessaging::{
    GetForegroundWindow, GetWindowRect, GetWindowTextLengthW, GetWindowTextW, GetWindowThreadProcessId, SW_SHOWNORMAL,
};

use super::input;
use super::system::{from_wide, join_mta, wide, Mta};
use crate::desktop::{Desktop, DesktopError, Outcome};
use crate::keys::{parse_keys, py_repr, VK_RETURN, VK_WIN};
use crate::logging as log;
use crate::opening::{builtin_app, casefold, classify, match_app, Env, Kind};
use crate::screen::{choose_elements, element_dict, is_edit_role, role_of, screen, RawElement, MAX_ELEMENTS};

const SETTLE_MAX: Duration = Duration::from_millis(1200);
const SETTLE_STEP: Duration = Duration::from_millis(100);
const SETTLE_MIN: Duration = Duration::from_millis(250);
/// A button that opens a dialog can block until the dialog closes.
const PRESS_TIMEOUT: f64 = 2.0;
/// Start a program without a console window flashing up.
const CREATE_NO_WINDOW: u32 = 0x0800_0000;

const LOG: &str = "companion.windows";

/// An installed app, by the way it is started.
#[derive(Debug, Clone)]
enum App {
    /// A Start menu entry (also store apps): `shell:AppsFolder\<id>`.
    StartMenu(String),
    /// A shortcut file.
    Shortcut(PathBuf),
}

type AppIndex = Arc<Mutex<Option<HashMap<String, App>>>>;

struct Uia {
    automation: IUIAutomation,
    request: IUIAutomationCacheRequest,
    condition: IUIAutomationCondition,
}

/// One control of the last screen, kept so that a command can act on it.
struct Kept {
    element: IUIAutomationElement,
    role: &'static str,
    name: String,
}

/// A control as it was read, before choosing which ones to show.
struct Found {
    element: IUIAutomationElement,
    role: &'static str,
    raw: RawElement,
}

pub struct WindowsDesktop {
    uia: Option<Uia>,
    kept: HashMap<i64, Kept>,
    apps: AppIndex,
}

// The UI Automation objects inside are created on the companion's desktop
// thread and used there; actions that may block run on helper threads. All of
// those threads join the multithreaded apartment, where a COM object may be
// called from any thread.
unsafe impl Send for WindowsDesktop {}

impl Default for WindowsDesktop {
    fn default() -> Self {
        Self::new()
    }
}

impl WindowsDesktop {
    pub fn new() -> Self {
        let apps: AppIndex = Arc::new(Mutex::new(None));
        let index = apps.clone();
        let _ = thread::Builder::new().name("app-index".into()).spawn(move || {
            let found = index_apps();
            log::info(LOG, &format!("indexed {} installed apps", found.len()));
            if let Ok(mut slot) = index.lock() {
                *slot = Some(found);
            }
        });
        WindowsDesktop { uia: None, kept: HashMap::new(), apps }
    }

    /// COM on this thread and the UI Automation objects, made once.
    fn ensure(&mut self) -> Outcome<&Uia> {
        join_mta();
        if self.uia.is_none() {
            let made = unsafe { make_uia() }
                .map_err(|e| DesktopError::other(format!("UI Automation is not available: {}", e.message())))?;
            self.uia = Some(made);
        }
        Ok(self.uia.as_ref().expect("made above"))
    }

    fn scan(&mut self, window: HWND) -> windows::core::Result<Vec<Found>> {
        let uia = self.uia.as_ref().expect("ensure() ran");
        unsafe {
            let root = uia.automation.ElementFromHandle(window)?;
            let (all, cached) = match root.FindAllBuildCache(TreeScope_Descendants, &uia.condition, &uia.request) {
                Ok(all) => (all, true),
                Err(e) => {
                    // Some apps fail the cached query: read each control live instead.
                    log::debug(LOG, &format!("cached scan failed ({}); reading live", e.message()));
                    (root.FindAll(TreeScope_Descendants, &uia.condition)?, false)
                }
            };
            let mut count = all.Length()?.max(0);
            if !cached {
                // Without the cache every property is a call into the other app: stop early.
                count = count.min(MAX_ELEMENTS as i32 * 4);
            }
            let mut found = Vec::with_capacity(count as usize);
            for index in 0..count {
                if let Ok(element) = all.GetElement(index) {
                    if let Some(item) = read(element, cached) {
                        found.push(item);
                    }
                }
            }
            Ok(found)
        }
    }

    fn kept(&self, element: i64) -> Outcome<&Kept> {
        self.kept.get(&element).ok_or_else(|| DesktopError::command("That control is no longer on the screen."))
    }

    /// How many installed apps were found, once the list is made.
    pub fn app_count(&self) -> Option<usize> {
        self.apps.lock().ok().and_then(|slot| slot.as_ref().map(HashMap::len))
    }

    /// The installed apps by name; waits a little for the index when it is still being made.
    fn apps(&self, wait: Duration) -> HashMap<String, App> {
        let deadline = Instant::now() + wait;
        loop {
            if let Ok(slot) = self.apps.lock() {
                if let Some(apps) = slot.as_ref() {
                    return apps.clone();
                }
            }
            if Instant::now() >= deadline {
                return HashMap::new();
            }
            sleep(Duration::from_millis(100));
        }
    }
}

unsafe fn make_uia() -> windows::core::Result<Uia> {
    let automation: IUIAutomation = CoCreateInstance(&CUIAutomation, None, CLSCTX_INPROC_SERVER)?;
    let request = automation.CreateCacheRequest()?;
    for property in [
        UIA_NamePropertyId,
        UIA_ControlTypePropertyId,
        UIA_IsEnabledPropertyId,
        UIA_HasKeyboardFocusPropertyId,
        UIA_IsPasswordPropertyId,
        UIA_BoundingRectanglePropertyId,
        UIA_ValueValuePropertyId,
    ] {
        request.AddProperty(property)?;
    }
    // What a person can see and use: the control view, without what is off the screen.
    let on_screen = automation.CreatePropertyCondition(UIA_IsOffscreenPropertyId, &VARIANT::from(false))?;
    let condition = automation.CreateAndCondition(&automation.ControlViewCondition()?, &on_screen)?;
    Ok(Uia { automation, request, condition })
}

/// One control's properties; None when it has gone away or is of no use.
unsafe fn read(element: IUIAutomationElement, cached: bool) -> Option<Found> {
    let control_type = if cached { element.CachedControlType() } else { element.CurrentControlType() }.ok()?;
    let role = role_of(control_type.0)?;
    let rect = if cached { element.CachedBoundingRectangle() } else { element.CurrentBoundingRectangle() }.ok()?;
    let name = if cached { element.CachedName() } else { element.CurrentName() }.ok()?;
    let enabled = if cached { element.CachedIsEnabled() } else { element.CurrentIsEnabled() }.ok()?;
    let focused = if cached { element.CachedHasKeyboardFocus() } else { element.CurrentHasKeyboardFocus() }.ok()?;
    let password = if cached { element.CachedIsPassword() } else { element.CurrentIsPassword() }.ok()?;
    let mut value = String::new();
    if is_edit_role(role) || role == "slider" {
        let read = if cached {
            element.GetCachedPropertyValue(UIA_ValueValuePropertyId)
        } else {
            element.GetCurrentPropertyValue(UIA_ValueValuePropertyId)
        };
        if let Ok(variant) = read {
            value = variant_text(&variant);
        }
    }
    let raw = RawElement {
        role: Some(role.to_string()),
        name: text_of(&name),
        value,
        enabled: enabled.as_bool(),
        focused: focused.as_bool(),
        password: password.as_bool(),
        width: (rect.right - rect.left) as f64,
        height: (rect.bottom - rect.top) as f64,
    };
    Some(Found { element, role, raw })
}

/// A Windows string as ours.
fn text_of(text: &BSTR) -> String {
    String::from_utf16_lossy(text)
}

/// The text a property holds; empty when it holds something else.
unsafe fn variant_text(variant: &VARIANT) -> String {
    if variant.vt() != VT_BSTR {
        return String::new();
    }
    text_of(&variant.Anonymous.Anonymous.Anonymous.bstrVal)
}

fn foreground() -> HWND {
    unsafe { GetForegroundWindow() }
}

fn window_title(window: HWND) -> String {
    if window.0.is_null() {
        return String::new();
    }
    unsafe {
        let length = GetWindowTextLengthW(window).max(0) as usize;
        let mut buffer = vec![0u16; length + 2];
        let copied = GetWindowTextW(window, &mut buffer).max(0) as usize;
        String::from_utf16_lossy(&buffer[..copied.min(buffer.len())])
    }
}

/// The program a window belongs to, as a lower-case file name ("notepad.exe").
fn window_app(window: HWND) -> String {
    if window.0.is_null() {
        return String::new();
    }
    unsafe {
        let mut process = 0u32;
        GetWindowThreadProcessId(window, Some(&mut process));
        let Ok(handle) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, process) else {
            return String::new();
        };
        let mut buffer = vec![0u16; 1024];
        let mut size = buffer.len() as u32;
        let named = QueryFullProcessImageNameW(handle, PROCESS_NAME_WIN32, PWSTR(buffer.as_mut_ptr()), &mut size);
        let _ = CloseHandle(handle);
        if named.is_err() {
            return String::new();
        }
        let path = from_wide(&buffer);
        Path::new(&path).file_name().map(|name| name.to_string_lossy().to_lowercase()).unwrap_or_default()
    }
}

/// Where to click a control: its clickable point, else the middle of its rectangle.
unsafe fn centre(element: &IUIAutomationElement) -> Outcome<(f64, f64)> {
    let mut point = POINT::default();
    if let Ok(clickable) = element.GetClickablePoint(&mut point) {
        if clickable.as_bool() {
            return Ok((point.x as f64, point.y as f64));
        }
    }
    let rect: RECT = match element.CurrentBoundingRectangle() {
        Ok(rect) => rect,
        Err(_) => element.CachedBoundingRectangle().unwrap_or_default(),
    };
    if rect.right <= rect.left || rect.bottom <= rect.top {
        return Err(DesktopError::command("That control is not visible on the screen."));
    }
    Ok(((rect.left + rect.right) as f64 / 2.0, (rect.top + rect.bottom) as f64 / 2.0))
}

unsafe fn click(element: &IUIAutomationElement) -> Outcome {
    let (x, y) = centre(element)?;
    input::click(x, y).map_err(DesktopError::command)
}

/// Open what is closed and close what is open; false for something that cannot do either.
unsafe fn expand(pattern: &IUIAutomationExpandCollapsePattern) -> bool {
    match pattern.CurrentExpandCollapseState() {
        Ok(state) if state == ExpandCollapseState_LeafNode => false,
        Ok(state) if state == ExpandCollapseState_Expanded => pattern.Collapse().is_ok(),
        Ok(_) => pattern.Expand().is_ok(),
        Err(_) => false,
    }
}

/// Run an action that may block (a button that opens a modal dialog returns
/// only when the dialog closes). Still running after `seconds` counts as done.
fn bounded<F>(seconds: f64, action: F) -> Outcome
where
    F: FnOnce() -> Outcome + Send + 'static,
{
    let (done, result) = mpsc::channel();
    let spawned = thread::Builder::new().name("uia-action".into()).spawn(move || {
        join_mta();
        let _ = done.send(action());
    });
    if let Err(e) = spawned {
        return Err(DesktopError::other(format!("could not start the action: {e}")));
    }
    match result.recv_timeout(Duration::from_secs_f64(seconds)) {
        Ok(outcome) => outcome,
        Err(RecvTimeoutError::Timeout) => Ok(()),
        Err(RecvTimeoutError::Disconnected) => Err(DesktopError::other("the action stopped unexpectedly")),
    }
}

fn typed(result: Result<(), String>) -> Outcome {
    result.map_err(DesktopError::command)
}

impl Desktop for WindowsDesktop {
    fn observe(&mut self) -> Outcome<Value> {
        self.ensure()?;
        let window = foreground();
        let (title, app) = (window_title(window), window_app(window));
        self.kept.clear();
        if window.0.is_null() {
            return Ok(screen(&title, &app, Vec::new()));
        }
        let found = match self.scan(window) {
            Ok(found) => found,
            Err(e) => {
                // For example a window we may not inspect: it runs as administrator.
                log::warn(LOG, &format!("could not read the window {}: {}", py_repr(&title), e.message()));
                return Ok(screen(&title, &app, Vec::new()));
            }
        };
        let raw: Vec<RawElement> = found.iter().map(|item| item.raw.clone()).collect();
        let mut elements = Vec::new();
        for (position, index) in choose_elements(&raw).into_iter().enumerate() {
            let id = position as i64 + 1;
            let item = &found[index];
            let r = &item.raw;
            elements.push(element_dict(id, item.role, &r.name, &r.value, r.enabled, r.focused, r.password));
            self.kept.insert(id, Kept { element: item.element.clone(), role: item.role, name: r.name.clone() });
        }
        Ok(screen(&title, &app, elements))
    }

    fn press(&mut self, element: i64) -> Outcome {
        self.ensure()?;
        let kept = self.kept(element)?;
        let (target, role) = (Mta::new(kept.element.clone()), kept.role);
        bounded(PRESS_TIMEOUT, move || unsafe {
            let target = target.get();
            if role == "edit" || role == "document" {
                // Pressing a text box means: put the cursor in it.
                let _ = target.SetFocus();
                return click(target);
            }
            // The control's own way of being pressed first; a click only when it has none.
            if let Ok(pattern) = target.GetCurrentPatternAs::<IUIAutomationInvokePattern>(UIA_InvokePatternId) {
                if pattern.Invoke().is_ok() {
                    return Ok(());
                }
            }
            if let Ok(pattern) = target.GetCurrentPatternAs::<IUIAutomationSelectionItemPattern>(UIA_SelectionItemPatternId) {
                if pattern.Select().is_ok() {
                    return Ok(());
                }
            }
            if let Ok(pattern) = target.GetCurrentPatternAs::<IUIAutomationTogglePattern>(UIA_TogglePatternId) {
                if pattern.Toggle().is_ok() {
                    return Ok(());
                }
            }
            if let Ok(pattern) = target.GetCurrentPatternAs::<IUIAutomationExpandCollapsePattern>(UIA_ExpandCollapsePatternId) {
                if expand(&pattern) {
                    return Ok(());
                }
            }
            if let Ok(pattern) =
                target.GetCurrentPatternAs::<IUIAutomationLegacyIAccessiblePattern>(UIA_LegacyIAccessiblePatternId)
            {
                if pattern.DoDefaultAction().is_ok() {
                    return Ok(());
                }
            }
            click(target)
        })
    }

    fn type_text(&mut self, element: Option<i64>, text: &str) -> Outcome {
        let Some(element) = element else {
            return typed(input::text(text));
        };
        self.ensure()?;
        let kept = self.kept(element)?;
        let (target, role) = (Mta::new(kept.element.clone()), kept.role);
        let single_line = matches!(role, "edit" | "combobox" | "spinner") && !text.contains('\n') && !text.contains('\t');
        let text = text.to_string();
        let seconds = PRESS_TIMEOUT.max(2.0 + text.chars().count() as f64 / 200.0);
        bounded(seconds, move || unsafe {
            let target = target.get();
            let _ = target.SetFocus();
            if single_line {
                // Setting the value is exact and instant; the keyboard is the fallback.
                if let Ok(pattern) = target.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId) {
                    let read_only = pattern.CurrentIsReadOnly().map(|b| b.as_bool()).unwrap_or(true);
                    if !read_only && pattern.SetValue(&BSTR::from(text.as_str())).is_ok() {
                        if let Ok(now) = pattern.CurrentValue() {
                            if text_of(&now) == text {
                                return Ok(());
                            }
                        }
                    }
                }
            }
            click(target)?;
            sleep(Duration::from_millis(80));
            if single_line {
                // Replace what the field held, as setting the value would.
                if let Ok(chords) = parse_keys("ctrl+a") {
                    if let Some(select_all) = chords.first() {
                        typed(input::chord(select_all))?;
                    }
                }
                sleep(Duration::from_millis(30));
            }
            typed(input::text(&text))
        })
    }

    fn key(&mut self, keys: &str) -> Outcome {
        let chords = parse_keys(keys).map_err(|e| DesktopError::command(e.to_string()))?;
        for (position, chord) in chords.iter().enumerate() {
            if position > 0 {
                sleep(Duration::from_millis(120));
            }
            typed(input::chord(chord))?;
        }
        Ok(())
    }

    fn open(&mut self, target: &str) -> Outcome {
        if target.trim().is_empty() {
            return Err(DesktopError::command("Nothing to open."));
        }
        let what = classify(target, &Env::system());
        let failed = |problem: String| DesktopError::command(format!("Windows could not open {}: {problem}", py_repr(target)));
        if matches!(what.kind, Kind::Url | Kind::Path) {
            return shell_open(&what.value).map_err(failed);
        }
        let apps = self.apps(Duration::from_secs(5));
        let names: Vec<String> = apps.keys().cloned().collect();
        if let Some(name) = match_app(&what.value, &names) {
            log::info(LOG, &format!("opening app {}", py_repr(name)));
            return match &apps[name] {
                App::Shortcut(path) => shell_open(&path.to_string_lossy()).map_err(failed),
                App::StartMenu(id) => Command::new("explorer.exe")
                    .arg(format!("shell:AppsFolder\\{id}"))
                    .creation_flags(CREATE_NO_WINDOW)
                    .spawn()
                    .map(|_| ())
                    .map_err(|e| failed(e.to_string())),
            };
        }
        if let Some(program) = builtin_app(&what.value) {
            match shell_open(program) {
                Ok(()) => return Ok(()),
                Err(e) => log::debug(LOG, &format!("could not start {program}: {e}")),
            }
        }
        // The last resort is what a person does: press Win, type the name, press Enter.
        typed(input::tap(VK_WIN))?;
        sleep(Duration::from_millis(700));
        typed(input::text(&what.value))?;
        sleep(Duration::from_millis(1000));
        typed(input::tap(VK_RETURN))
    }

    fn scroll(&mut self, direction: &str, amount: i64) -> Outcome {
        let window = foreground();
        if !window.0.is_null() {
            // The wheel goes to the window under the pointer.
            let mut rect = RECT::default();
            if unsafe { GetWindowRect(window, &mut rect) }.is_ok() {
                let _ = input::move_to((rect.left + rect.right) as f64 / 2.0, (rect.top + rect.bottom) as f64 / 2.0);
                sleep(Duration::from_millis(30));
            }
        }
        let notches = if amount == 0 { 3 } else { amount.clamp(1, 30) } as i32;
        typed(input::wheel(if direction == "up" { notches } else { -notches }))
    }

    /// Wait until the foreground window and its title stop changing (at most SETTLE_MAX).
    fn settle(&mut self) {
        let started = Instant::now();
        let mut last: Option<(isize, String)> = None;
        loop {
            sleep(SETTLE_STEP);
            let window = foreground();
            let now = (window.0 as isize, window_title(window));
            let elapsed = started.elapsed();
            if (last.as_ref() == Some(&now) && elapsed >= SETTLE_MIN) || elapsed >= SETTLE_MAX {
                return;
            }
            last = Some(now);
        }
    }

    fn find(&mut self, name: &str) -> Option<i64> {
        let wanted = casefold(name.trim());
        if wanted.is_empty() {
            return None;
        }
        let mut ids: Vec<i64> = self.kept.iter().filter(|(_, kept)| casefold(kept.name.trim()) == wanted).map(|(id, _)| *id).collect();
        ids.sort_unstable();
        ids.first().copied()
    }
}

/// Open a file, a folder, a program or an address the way double-clicking it would.
fn shell_open(what: &str) -> Result<(), String> {
    let target = wide(what);
    let result = unsafe { ShellExecuteW(None, w!("open"), PCWSTR(target.as_ptr()), None, None, SW_SHOWNORMAL) };
    // Windows reports success as a number above 32.
    if result.0 as isize > 32 {
        Ok(())
    } else {
        Err(format!("error {}", result.0 as isize))
    }
}

/// Installed apps by display name: the Start menu list, plus shortcut files.
fn index_apps() -> HashMap<String, App> {
    let mut apps: HashMap<String, App> = HashMap::new();
    let listed = Command::new("powershell.exe")
        .args([
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json -Compress",
        ])
        .stdin(Stdio::null())
        .stderr(Stdio::null())
        .creation_flags(CREATE_NO_WINDOW)
        .output();
    match listed {
        Ok(output) => {
            let text = String::from_utf8_lossy(&output.stdout);
            let entries = match serde_json::from_str::<Value>(text.trim()) {
                Ok(Value::Array(entries)) => entries,
                Ok(one @ Value::Object(_)) => vec![one],
                _ => Vec::new(),
            };
            for entry in entries {
                if let (Some(name), Some(id)) = (entry.get("Name").and_then(Value::as_str), entry.get("AppID").and_then(Value::as_str)) {
                    if !name.is_empty() && !id.is_empty() {
                        apps.entry(name.to_string()).or_insert_with(|| App::StartMenu(id.to_string()));
                    }
                }
            }
        }
        // PowerShell missing or blocked: shortcuts still work.
        Err(e) => log::info(LOG, &format!("Start menu list unavailable: {e}")),
    }
    for base in ["ProgramData", "APPDATA"] {
        let Some(base) = std::env::var_os(base) else { continue };
        let folder = PathBuf::from(base).join("Microsoft").join("Windows").join("Start Menu").join("Programs");
        shortcuts(&folder, 0, &mut apps);
    }
    apps
}

fn shortcuts(folder: &Path, depth: usize, apps: &mut HashMap<String, App>) {
    if depth > 6 {
        return;
    }
    let Ok(entries) = std::fs::read_dir(folder) else { return };
    for entry in entries.flatten() {
        let path = entry.path();
        if path.is_dir() {
            shortcuts(&path, depth + 1, apps);
            continue;
        }
        let is_shortcut = path.extension().is_some_and(|ext| ext.eq_ignore_ascii_case("lnk"));
        let Some(name) = path.file_stem().map(|stem| stem.to_string_lossy().to_string()) else { continue };
        let lower = name.to_lowercase();
        if is_shortcut && !lower.starts_with("uninstall") && !lower.starts_with("remove ") {
            apps.entry(name).or_insert(App::Shortcut(path));
        }
    }
}

//! The indicator: a small pill at the bottom of the screen that says what
//! the assistant is doing ("Listening", "Working: press Save", ...).
//!
//! It never takes the keyboard or the mouse: clicks go through it. When to
//! show what is decided by `crate::indicator::Model`; this file draws it.

use std::ffi::c_void;
use std::sync::mpsc;
use std::sync::Mutex;
use std::thread;
use std::time::Duration;

use windows::core::w;
use windows::Win32::Foundation::{COLORREF, HINSTANCE, HWND, LPARAM, LRESULT, RECT, WPARAM};
use windows::Win32::Graphics::Gdi::{
    BeginPaint, CreateFontW, CreateRoundRectRgn, CreateSolidBrush, DeleteObject, DrawTextW, Ellipse, EndPaint, FillRect,
    GetStockObject, InvalidateRect, SelectObject, SetBkMode, SetTextColor, SetWindowRgn, CLEARTYPE_QUALITY, DEFAULT_CHARSET,
    DT_END_ELLIPSIS, DT_LEFT, DT_NOPREFIX, DT_SINGLELINE, DT_VCENTER, FONT_CLIP_PRECISION, FONT_OUTPUT_PRECISION, NULL_PEN,
    PAINTSTRUCT, TRANSPARENT,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::HiDpi::GetDpiForSystem;
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DispatchMessageW, GetClientRect, GetMessageW, PostMessageW, PostQuitMessage,
    RegisterClassW, SetLayeredWindowAttributes, SetWindowPos, ShowWindow, SystemParametersInfoW, TranslateMessage,
    HWND_TOPMOST, LWA_ALPHA, MSG, SPI_GETWORKAREA, SWP_NOACTIVATE, SWP_SHOWWINDOW, SW_HIDE,
    SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS, WM_APP, WM_DESTROY, WM_PAINT, WNDCLASSW, WS_EX_LAYERED, WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT, WS_POPUP,
};

use super::system::wide;
use crate::indicator::{Display, Phase, View};

/// Sent to the window when there is something new to show.
const WM_UPDATE: u32 = WM_APP + 1;

/// What to show, read by the window when it is told to update.
static VIEW: Mutex<Option<View>> = Mutex::new(None);

const fn rgb(red: u8, green: u8, blue: u8) -> COLORREF {
    COLORREF(red as u32 | (green as u32) << 8 | (blue as u32) << 16)
}

const BACKGROUND: COLORREF = rgb(11, 15, 25);
const TEXT: COLORREF = rgb(226, 232, 240);

fn colour(phase: Phase) -> COLORREF {
    match phase {
        Phase::Listening | Phase::Acting => rgb(34, 211, 238),
        Phase::Thinking => rgb(167, 139, 250),
        Phase::Speaking => rgb(52, 211, 153),
        Phase::Waiting => rgb(251, 191, 36),
        Phase::Done | Phase::Hidden => rgb(148, 163, 184),
    }
}

fn label(phase: Phase) -> &'static str {
    match phase {
        Phase::Listening => "Listening",
        Phase::Thinking => "Thinking",
        Phase::Acting => "Working",
        Phase::Speaking => "Speaking",
        Phase::Waiting => "Needs your OK",
        Phase::Done => "Done",
        Phase::Hidden => "",
    }
}

/// The window, once it exists. The handle is only ever used to post messages.
pub struct Overlay {
    window: isize,
}

impl Overlay {
    /// Create the (hidden) window on its own thread.
    pub fn start() -> Result<Overlay, String> {
        let (ready, made) = mpsc::channel();
        thread::Builder::new()
            .name("indicator".into())
            .spawn(move || unsafe { run(ready) })
            .map_err(|e| format!("could not start the indicator: {e}"))?;
        match made.recv_timeout(Duration::from_secs(5)) {
            Ok(Ok(window)) => Ok(Overlay { window }),
            Ok(Err(problem)) => Err(problem),
            Err(_) => Err("the indicator window did not appear".into()),
        }
    }
}

impl Display for Overlay {
    fn show(&mut self, view: &View) {
        if let Ok(mut slot) = VIEW.lock() {
            *slot = Some(view.clone());
        }
        unsafe {
            let _ = PostMessageW(Some(HWND(self.window as *mut c_void)), WM_UPDATE, WPARAM(0), LPARAM(0));
        }
    }
}

unsafe fn run(ready: mpsc::Sender<Result<isize, String>>) {
    let instance = match GetModuleHandleW(None) {
        Ok(module) => HINSTANCE(module.0),
        Err(e) => {
            let _ = ready.send(Err(e.message()));
            return;
        }
    };
    let class_name = w!("UpgradeLiveIndicator");
    let class = WNDCLASSW { lpfnWndProc: Some(window_proc), hInstance: instance, lpszClassName: class_name, ..Default::default() };
    RegisterClassW(&class);
    let made = CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        class_name,
        w!("Upgrade"),
        WS_POPUP,
        0,
        0,
        10,
        10,
        None,
        None,
        Some(instance),
        None,
    );
    let window = match made {
        Ok(window) => window,
        Err(e) => {
            let _ = ready.send(Err(e.message()));
            return;
        }
    };
    let _ = SetLayeredWindowAttributes(window, COLORREF(0), 238, LWA_ALPHA);
    let _ = ready.send(Ok(window.0 as isize));
    let mut message = MSG::default();
    while GetMessageW(&mut message, None, 0, 0).0 > 0 {
        let _ = TranslateMessage(&message);
        DispatchMessageW(&message);
    }
}

fn current() -> View {
    VIEW.lock().ok().and_then(|slot| slot.clone()).unwrap_or_else(View::hidden)
}

/// Size and place the pill: centred, a little above the taskbar.
unsafe fn place(window: HWND) {
    let scale = GetDpiForSystem().max(96) as f64 / 96.0;
    let mut area = RECT::default();
    let _ = SystemParametersInfoW(SPI_GETWORKAREA, 0, Some(&mut area as *mut RECT as *mut c_void), SYSTEM_PARAMETERS_INFO_UPDATE_FLAGS(0));
    let (width, height) = ((520.0 * scale) as i32, (40.0 * scale) as i32);
    let width = width.min((area.right - area.left - (48.0 * scale) as i32).max(120));
    let x = area.left + (area.right - area.left - width) / 2;
    let y = area.bottom - height - (56.0 * scale) as i32;
    // Rounded ends. Windows owns the region once it is set.
    let region = CreateRoundRectRgn(0, 0, width + 1, height + 1, height, height);
    SetWindowRgn(window, Some(region), true);
    let _ = SetWindowPos(window, Some(HWND_TOPMOST), x, y, width, height, SWP_NOACTIVATE | SWP_SHOWWINDOW);
    let _ = InvalidateRect(Some(window), None, true);
}

unsafe fn paint(window: HWND) {
    let view = current();
    let mut paint = PAINTSTRUCT::default();
    let surface = BeginPaint(window, &mut paint);
    let mut area = RECT::default();
    let _ = GetClientRect(window, &mut area);
    let scale = GetDpiForSystem().max(96) as f64 / 96.0;

    let background = CreateSolidBrush(BACKGROUND);
    FillRect(surface, &area, background);
    let _ = DeleteObject(background.into());

    // The dot says the state at a glance.
    let (dot, middle) = ((10.0 * scale) as i32, (area.bottom - area.top) / 2);
    let left = (16.0 * scale) as i32;
    let brush = CreateSolidBrush(colour(view.phase));
    let previous_brush = SelectObject(surface, brush.into());
    let previous_pen = SelectObject(surface, GetStockObject(NULL_PEN));
    let _ = Ellipse(surface, left, middle - dot / 2, left + dot, middle + dot / 2);
    SelectObject(surface, previous_pen);
    SelectObject(surface, previous_brush);
    let _ = DeleteObject(brush.into());

    let font = CreateFontW(
        -(15.0 * scale) as i32,
        0,
        0,
        0,
        500,
        0,
        0,
        0,
        DEFAULT_CHARSET,
        FONT_OUTPUT_PRECISION(0),
        FONT_CLIP_PRECISION(0),
        CLEARTYPE_QUALITY,
        0,
        w!("Segoe UI"),
    );
    let previous_font = SelectObject(surface, font.into());
    SetBkMode(surface, TRANSPARENT);
    SetTextColor(surface, TEXT);
    let words = if view.caption.is_empty() { label(view.phase).to_string() } else { format!("{}  \u{00b7}  {}", label(view.phase), view.caption) };
    let mut text = wide(&words);
    text.pop(); // DrawTextW takes the length, not a closing zero
    let mut line = RECT { left: left + dot + (10.0 * scale) as i32, top: area.top, right: area.right - (18.0 * scale) as i32, bottom: area.bottom };
    DrawTextW(surface, &mut text, &mut line, DT_LEFT | DT_SINGLELINE | DT_VCENTER | DT_END_ELLIPSIS | DT_NOPREFIX);
    SelectObject(surface, previous_font);
    let _ = DeleteObject(font.into());
    let _ = EndPaint(window, &paint);
}

unsafe extern "system" fn window_proc(window: HWND, message: u32, wparam: WPARAM, lparam: LPARAM) -> LRESULT {
    match message {
        WM_UPDATE => {
            if current().phase == Phase::Hidden {
                let _ = ShowWindow(window, SW_HIDE);
            } else {
                place(window);
            }
            LRESULT(0)
        }
        WM_PAINT => {
            paint(window);
            LRESULT(0)
        }
        WM_DESTROY => {
            PostQuitMessage(0);
            LRESULT(0)
        }
        _ => DefWindowProcW(window, message, wparam, lparam),
    }
}

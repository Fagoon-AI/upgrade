//! Windows builds get the icon, the version details and the manifest (visual
//! styles, per-monitor DPI) linked into the program. Other systems: nothing.

use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=build.rs");
    println!("cargo:rerun-if-changed=assets/upgrade.manifest");
    println!("cargo:rerun-if-changed=../assets/upgrade.ico");
    println!("cargo:rerun-if-env-changed=UPGRADE_APP_VERSION");
    println!("cargo:rerun-if-env-changed=WINDRES");
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }
    let here = PathBuf::from(env::var("CARGO_MANIFEST_DIR").expect("cargo sets CARGO_MANIFEST_DIR"));
    let out = PathBuf::from(env::var("OUT_DIR").expect("cargo sets OUT_DIR"));
    let version = env::var("UPGRADE_APP_VERSION")
        .ok()
        .filter(|v| !v.trim().is_empty())
        .unwrap_or_else(|| env::var("CARGO_PKG_VERSION").unwrap_or_default());
    let script = out.join("upgrade.rc");
    fs::write(&script, resource_script(&here, &version)).expect("write the resource script");

    let gnu = env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("gnu");
    let built = if gnu { windres(&script, &out) } else { rc(&script, &out) };
    match built {
        Ok(object) => println!("cargo:rustc-link-arg-bins={}", object.display()),
        Err(why) => println!("cargo:warning=building without the icon and the manifest: {why}"),
    }
}

fn forward(path: &Path) -> String {
    path.display().to_string().replace('\\', "/")
}

/// "2.0.5" -> "2,0,5,0".
fn numbers(version: &str) -> String {
    let mut parts: Vec<u16> = version
        .split(|c: char| !c.is_ascii_digit())
        .filter(|part| !part.is_empty())
        .take(4)
        .map(|part| part.parse().unwrap_or(0))
        .collect();
    parts.resize(4, 0);
    parts.iter().map(|n| n.to_string()).collect::<Vec<_>>().join(",")
}

fn resource_script(here: &Path, version: &str) -> String {
    let icon = forward(&here.join("../assets/upgrade.ico"));
    let manifest = forward(&here.join("assets/upgrade.manifest"));
    let numbers = numbers(version);
    format!(
        r#"1 ICON "{icon}"
1 24 "{manifest}"
1 VERSIONINFO
FILEVERSION {numbers}
PRODUCTVERSION {numbers}
FILEFLAGSMASK 0x3fL
FILEFLAGS 0x0L
FILEOS 0x40004L
FILETYPE 0x1L
FILESUBTYPE 0x0L
BEGIN
  BLOCK "StringFileInfo"
  BEGIN
    BLOCK "040904b0"
    BEGIN
      VALUE "CompanyName", "Fagoon AI"
      VALUE "FileDescription", "Upgrade"
      VALUE "FileVersion", "{version}"
      VALUE "InternalName", "Upgrade"
      VALUE "LegalCopyright", "Apache-2.0"
      VALUE "OriginalFilename", "Upgrade.exe"
      VALUE "ProductName", "Upgrade"
      VALUE "ProductVersion", "{version}"
    END
  END
  BLOCK "VarFileInfo"
  BEGIN
    VALUE "Translation", 0x409, 1200
  END
END
"#
    )
}

fn run(tool: &str, command: &mut Command) -> Result<(), String> {
    let output = command.output().map_err(|e| format!("{tool} could not be run ({e})"))?;
    if output.status.success() {
        return Ok(());
    }
    Err(format!("{tool} failed: {}", String::from_utf8_lossy(&output.stderr).trim()))
}

/// The GNU toolchain: windres makes an object file the linker takes as it is.
fn windres(script: &Path, out: &Path) -> Result<PathBuf, String> {
    let tool = env::var("WINDRES").ok().filter(|t| !t.is_empty()).unwrap_or_else(|| {
        let arch = env::var("CARGO_CFG_TARGET_ARCH").unwrap_or_default();
        if cfg!(windows) { "windres".into() } else { format!("{arch}-w64-mingw32-windres") }
    });
    let object = out.join("upgrade_resources.o");
    run(&tool, Command::new(&tool).arg("--output-format=coff").arg("-i").arg(script).arg("-o").arg(&object))?;
    Ok(object)
}

/// Microsoft's toolchain: rc makes a .res file, which its linker takes as it is.
fn rc(script: &Path, out: &Path) -> Result<PathBuf, String> {
    let compiled = out.join("upgrade.res");
    let mut output = std::ffi::OsString::from("/fo");
    output.push(&compiled);
    run("rc.exe", Command::new("rc.exe").arg("/nologo").arg(output).arg(script))?;
    Ok(compiled)
}

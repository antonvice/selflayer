fn main() {
    if std::env::var("CARGO_CFG_TARGET_OS").as_deref() == Ok("macos") {
        println!("cargo:rerun-if-changed=src/overlay/lens.m");
        println!("cargo:rerun-if-changed=src/location.m");
        cc::Build::new()
            .file("src/overlay/lens.m")
            .file("src/location.m")
            .flag("-fobjc-arc")
            .compile("selflayer_lens");
        for framework in ["CoreLocation", "Metal", "QuartzCore", "CoreMedia", "CoreVideo", "ScreenCaptureKit"] {
            println!("cargo:rustc-link-lib=framework={framework}");
        }
    }
    tauri_build::build()
}

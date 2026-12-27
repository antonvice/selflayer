// Run from repo root with cargo run --manifest-path scripts/render-glass/Cargo.toml
// This standalone generator does not link wgpu into Selflayer.
use rust_glass::{headless::Headless, prelude::*};
const W: u32 = 160;
const H: u32 = 94;
const STEP: u32 = W + 8;
const WIDTH: u32 = (4 * STEP + 16) * 2;
const HEIGHT: u32 = (H + 24) * 2;

struct Prism;
impl App for Prism {
    fn update(&mut self, ctx: &mut Context, _: &FrameInfo) {
        let mut pixels = Vec::new();
        for y in 0..HEIGHT {
            for x in 0..WIDTH {
                let u = (x as f32 / 2. - 12.) / STEP as f32;
                let y = y as f32 / 2. - 12.;
                let colors = [
                    [56., 162., 255.],
                    [250., 93., 181.],
                    [50., 221., 203.],
                    [169., 110., 253.],
                ];
                let tint = colors[(u.max(0.) as usize).min(3)];
                let t = u * 4.1;
                let a = y - 20. - 19. * (t + 0.4).sin() - 8. * (t * 2.1).sin();
                let b = y - 28. - 14. * (t - 0.6).sin() + 7. * (t * 1.4).sin();
                let glow = |v: f32| (-v * v).exp();
                let wash = 0.52 * glow(a / 11.) + 0.24 * glow(b / 6.) + 0.4 * glow((a - 5.) / 2.);
                let filament = glow((a - 4.) / 0.85) + 0.6 * glow((b + 2.) / 0.85);
                for c in tint {
                    pixels.push((c * wash + filament * 170.) as u8)
                }
                pixels.push(255);
            }
        }
        let bg = ctx.add_image(WIDTH, HEIGHT, pixels);
        let layer = ctx.layer(Id::new("cards"), Order::Content);
        let frame = rect(0., 0., WIDTH as f32 / 2., HEIGHT as f32 / 2.);
        let mut p = ctx.painter(layer, frame);
        p.image(frame, 0., bg, rect(0., 0., 1., 1.), Color::WHITE);
        for i in 0..4 {
            let card = rect((12 + i * STEP) as f32, 12., W as f32, H as f32);
            let material = Material {
                refraction: 21.,
                depth: 12.,
                blur: 0.8,
                dispersion: 0.18,
                dark_range: (0., 1.),
                ..Material::CLEAR
            };
            p.glass(&Glass::new(card, 17., material).darkness(1.));
        }
    }
}
fn main() {
    let mut host = Headless::new(WIDTH, HEIGHT, 2.).unwrap();
    host.step(&mut Prism, 1. / 60., &[]);
    println!("{}", host.describe());
    let frame = host.pixels();
    // Crop each lens and unpremultiply the light over black for WebKit compositing.
    let mut atlas = Vec::new();
    for y in 24..24 + 2 * H {
        for i in 0..4 {
            let j = ((y * WIDTH + 24 + 2 * i * STEP) * 4) as usize;
            for rgba in frame[j..j + 8 * W as usize].chunks_exact(4) {
                let alpha = rgba[..3].iter().copied().max().unwrap();
                for c in &rgba[..3] {
                    atlas.push((u16::from(*c) * 255 / u16::from(alpha.max(1))) as u8)
                }
                atlas.push(alpha);
            }
        }
    }
    let mut png = png::Encoder::new(
        std::fs::File::create("web/punk-glass.png").unwrap(),
        8 * W,
        2 * H,
    );
    png.set_color(png::ColorType::Rgba);
    png.write_header()
        .unwrap()
        .write_image_data(&atlas)
        .unwrap();
}

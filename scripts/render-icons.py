"""Rebuild app icons and the monochrome menu template from art/selflayer.svg."""
from pathlib import Path
from shutil import copyfile
from subprocess import run
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

root = Path(__file__).resolve().parent.parent
source = root / "art/selflayer.svg"
icons = root / "src-tauri/icons"
svg = "{http://www.w3.org/2000/svg}"

with TemporaryDirectory() as work:
    temp = Path(work)
    master = temp / "master.png"
    run(["rsvg-convert", "-o", master, source], check=True)
    output = temp / "icons"
    run(["node", "node_modules/@tauri-apps/cli/tauri.js", "icon", master, "-o", output],
        cwd=root, check=True)
    for generated in output.iterdir():
        if generated.is_file():
            copyfile(generated, icons / generated.name)
    copyfile(icons / "64x64.png", root / "web/selflayer-mark.png")

    # Leave a separate optical corner for the native residency indicator.
    mark = ET.parse(source).find(".//*[@id='ribbons']")
    template = ET.Element(svg + "svg", viewBox="14 12 78 78", width="44", height="44")
    template.append(mark)
    ET.register_namespace("", svg[1:-1])
    run(["rsvg-convert", "-o", icons / "menu-mark.png"], input=ET.tostring(template), check=True)

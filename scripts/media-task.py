"""Prepare an owner-selected local file for Selflayer's speech or vision engine."""
import argparse
import base64
from io import BytesIO
import json
import math
from pathlib import Path
import subprocess
import tempfile
from launcher_media import image_input, media_tool


def prepare(kind, path, app):
    if not path.is_file():
        raise ValueError("The selected file is unavailable.")
    if kind=="image":
        image=image_input(path)
        image.thumbnail((1280,1280))
    else:
        info=json.loads(media_tool("ffprobe",["-v","error","-show_entries","format=duration:stream=codec_type","-of","json",str(path)]))
        length=float(info["format"]["duration"])
        streams={row["codec_type"] for row in info.get("streams",[])}
        if not math.isfinite(length) or length<=0 or kind not in streams:
            raise ValueError("This file has no readable "+kind+" track.")
        if kind=="audio":
            if length>120: raise ValueError("Choose an audio clip of up to two minutes.")
            with tempfile.TemporaryDirectory() as folder:
                wav=Path(folder)/"speech.wav"
                media_tool("ffmpeg",["-v","error","-nostdin","-i",str(path),"-t","120","-vn","-ar","16000","-ac","1","-c:a","pcm_s16le",str(wav)],timeout=55)
                result=subprocess.run([str(app),"--transcribe-file",str(wav),"--language",args_language()],
                                      capture_output=True,text=True,timeout=180)
                if result.returncode: raise ValueError("Nemotron could not transcribe this clip.")
                text=json.loads(result.stdout)["text"].strip()
                return {"text":text or "No speech detected."}
        from PIL import Image, ImageDraw
        image=Image.new("RGB",(832,510),"#111616")
        draw=ImageDraw.Draw(image)
        for i in range(4):
            stamp=length*i/4
            raw=media_tool("ffmpeg",["-v","error","-nostdin","-ss",str(stamp),"-i",str(path),"-frames:v","1","-vf",
                        "scale=400:222:force_original_aspect_ratio=decrease","-f","image2pipe","-c:v","mjpeg","-"])
            if not raw:raise ValueError("A video frame could not be read.")
            with Image.open(BytesIO(raw)) as frame:
                x,y=(i%2)*416,(i//2)*255
                image.paste(frame.convert("RGB"),(x+(416-frame.width)//2,y))
                draw.text((x+8,y+228),f"{stamp:.1f} s",fill="white")
    buf=BytesIO()
    image.convert("RGB").save(buf,format="JPEG",quality=87)
    return {"image":"data:image/jpeg;base64,"+base64.b64encode(buf.getvalue()).decode("ascii")}


def args_language():
    import os
    value=os.environ.get("WHISPERPUNK_MEDIA_LANGUAGE","en_ru")
    return value if value in ("en_ru","en","ru") else "en_ru"


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind",choices=("image","video","audio"));parser.add_argument("path",type=Path);parser.add_argument("app",type=Path)
    a=parser.parse_args()
    try:print(json.dumps(prepare(a.kind,a.path,a.app)))
    except (KeyError,ValueError,OSError,subprocess.SubprocessError) as e:parser.exit(1,str(e)+"\n")

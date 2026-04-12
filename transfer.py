from __future__ import annotations

import json
import argparse
import shutil
import re
import logging
import tempfile
import subprocess
from pathlib import Path
from datetime import datetime

logger = logging.getLogger(__name__)

VIDEO_TO_CONVERT_FOLDER = Path("/nfs/bubuflix/Bubuflix/Vidéos à convertir/")
BACKUP_FOLDER = Path("/nfs/bubuflix/Bubuflix/Vidéos 2")
VIDEO_FOLDER = Path("/nfs/bubuflix/Bubuflix/Vidéos")

PRESET = "celuiquejaimebien.json"
PRESET_NAME = "CustomPreset"

VIDEO_EXTENSIONS = {
    ".mp4",
    ".mkv",
    ".avi",
    ".mov",
    ".wmv",
    ".flv",
    ".webm",
    ".m4v",
    ".mpg",
    ".mpeg",
    ".m2v",
    ".ts",
    ".m2ts",
}

HANDBRAKE_CMD = ["flatpak", "run", "--command=HandBrakeCLI", "fr.handbrake.ghb"]


def copy_to_tmpdir(path: Path, tmpdir: Path) -> Path:
    """Copy a file to a temporary directory, preserving the original file name."""
    tmpfile = tmpdir / path.name
    logging.info("Copying %s to %s", path, tmpfile)
    shutil.copy(path, tmpfile)
    return tmpfile


def rename(path: Path) -> Path:
    """Rename a file to a new name if it already exists.

    If the new name already exists, append a number to the new name.
    If new name exists, append a number to the new name.
    """
    if not path.exists():
        return path

    new_name = path.with_name(path.stem + "_1" + path.suffix)
    if new_name.exists():
        i = 2

        while new_name.exists():
            new_name = path.with_name(path.stem + f"_{i}" + path.suffix)
            i += 1

    return new_name


SUBTITLE_PATTERN = re.compile(
    r"Stream #\d+:\d+\((?P<language>[a-z]+)\): Subtitle: (?P<type>[\w ]+)"
)

FORBIDDEN_SUBTITLES_CODECS = {
    "hdmv_pgs_subtitle",
    "dvd_subtitle",
    "none",
    "unknown",
}

def get_bad_subtitles(path: Path) -> list[dict]:
    process = subprocess.run(
        ["ffprobe", str(path), "-of", "json", "-show_streams"], capture_output=True
    )
    output = process.stdout.decode()
    data = json.loads(output)
    bad_subtitles = []
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "subtitle":
            logging.info("Found subtitle stream: %s", stream)
            if (codec_name := stream.get("codec_name")) is None:
                logging.warning("Subtitle stream has no codec name")
                bad_subtitles.append(stream)
                continue
            if codec_name.lower() in FORBIDDEN_SUBTITLES_CODECS:
                logging.warning("Subtitle stream codec is '%s', skipping", codec_name)
                bad_subtitles.append(stream)
                continue


    logger.info("Bad subtitles found: %s", bad_subtitles)

    return bad_subtitles


def convert(path: Path, ffmpeg: bool = False, mp4: bool = False) -> Path:
    output_folder = path.parent / "converted"
    output_folder.mkdir(exist_ok=True)
    output_path = output_folder / path.name

    logging.info("Getting info on subtitles")
    bad_subtitles = get_bad_subtitles(path)

    logging.info("Converting %s to %s", path, output_path)

    if ffmpeg:
        if mp4 or path.suffix.lower() == ".webm":
            output_path = output_path.with_suffix(".mp4")
        output_path = rename(output_path)
        cmd = ["ffmpeg"]
        cmd.extend(["-i", str(path)])
        cmd.extend(["-c:v", "libx264", "-preset", "fast", "-profile:v", "main"])
        cmd.extend(["-level:v", "3.1", "-crf", "21", "-r", "30"])
        cmd.extend(["-pix_fmt", "yuv420p"])
        cmd.extend(
            [
                "-vf",
                "scale='if(gt(iw,ih),-2,720)':'if(gt(iw,ih),720,-2)',setsar=1,yadif",
            ]
        )
        cmd.extend(["-c:a", "aac", "-b:a", "160k", "-ac", "2", "-ar", "44100"])
        cmd.extend(["-map", "0:s?"])
        for subtitle in bad_subtitles:
            cmd.extend(["-map", f"-0:{subtitle['index']}"])
        else:
            cmd.extend(["-c:s", "copy"])
        cmd.extend(["-map", "0:v", "-map", "0:a"])
        cmd.extend(["-metadata", f'title="{path.stem}"'])
        cmd.extend(["-movflags", "+faststart"])
        cmd.append(str(output_path))

        logger.info("Running command: %s", " ".join(cmd))

        subprocess.run(
            cmd,
            check=True,
        )
    else:
        subprocess.run(
            [
                *HANDBRAKE_CMD,
                "-i",
                str(path),
                "-o",
                str(output_path),
                "--preset-import-file",
                PRESET,
                "--preset",
                PRESET_NAME,
            ],
            check=True,
        )

    return output_path


def get_date() -> Path:
    """Return today's date in YYYYMMDD format."""
    now = datetime.now()
    full_date = now.strftime("%Y%m%d")
    year_date = now.strftime("%Y")
    month_date = now.strftime("%m")

    return Path(year_date) / month_date / full_date


def create_output_folder(path: Path) -> Path:
    """Create a folder in output folder with name as today's date."""
    output_folder = path / get_date()
    output_folder.mkdir(parents=True, exist_ok=True)
    return output_folder


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--input-folder",
        type=Path,
        help="Input folder",
        default=VIDEO_TO_CONVERT_FOLDER,
    )
    parser.add_argument(
        "--output-folder", type=Path, help="Output folder", default=VIDEO_FOLDER
    )
    parser.add_argument(
        "--parallel",
        "-p",
        type=int,
        default=1,
        help="Number of parallel processes",
    )
    parser.add_argument(
        "--ffmpeg",
        "-f",
        action="store_true",
        help="Use ffmpeg instead of HandBrakeCLI",
    )

    args = parser.parse_args()
    input_folder = args.input_folder
    output_folder = args.output_folder
    backup_folder = output_folder.parent / "Backup_vidéos"

    for folder in [input_folder, output_folder, backup_folder]:
        folder.mkdir(parents=True, exist_ok=True)

    logging.basicConfig(level=logging.INFO)

    for path in input_folder.rglob("*"):
        if not path.is_file():
            continue

        if not path.suffix.lower() in VIDEO_EXTENSIONS:
            continue

        with tempfile.TemporaryDirectory() as tmpdir:
            tmpdir = Path(tmpdir)

            tmpfile = copy_to_tmpdir(path, tmpdir)
            try:
                output_path = convert(tmpfile, ffmpeg=args.ffmpeg)
            except subprocess.CalledProcessError:
                logging.error("Failed to convert %s", tmpfile)
                continue
            else:
                logging.info("Moving %s to %s", output_path, output_folder)
                if not output_path.exists():
                    logging.error("Output file %s does not exist", output_path)
                    continue
                shutil.move(output_path, create_output_folder(output_folder))

        try:
            shutil.move(path, backup_folder)
        except shutil.Error:
            logging.error("Failed to move %s to %s", path, backup_folder)


if __name__ == "__main__":
    main()

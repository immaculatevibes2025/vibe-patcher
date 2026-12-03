"""Patching disc images (PS1, PS2, PSP, Saturn, Sega CD, Dreamcast, GameCube).

The patch goes onto a copy of the image, never the original:
- CHD / CSO are compressed, so they're first unpacked to a temp folder with the bundled
  chdman (MAME) / maxcso; the patched copy is a plain .bin/.cue or .iso.
- BIN/CUE and GDI: the patch goes onto the data track (the .cue's first file, the
  .gdi's largest track); the other tracks are copied along and a new .cue / .gdi points
  at the patched set.
- IPS / PPF patches are written straight into the copied file (disc images are too big
  to hold in memory); BPS / UPS / xdelta patch the file in memory.
"""
import os
import re
import shutil
import subprocess
import tempfile

from patcher import PatchError, apply_patch_file, patch_in_place

TOOLS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "tools")
SHEETS = (".cue", ".gdi")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _tool(name):
    path = os.path.join(TOOLS, name + ".exe")
    return path if os.path.isfile(path) else shutil.which(name)


def _run(args, what):
    r = subprocess.run(args, capture_output=True, text=True, creationflags=NO_WINDOW)
    if r.returncode:
        raise PatchError(f"Couldn't unpack the {what}: "
                         f"{(r.stderr or r.stdout).strip().splitlines()[-1:] or ['error']}")


def unpack(image, tmp, progress=lambda *a: None):
    """A plain image to patch: CHD -> .cue + .bin (CD) or .iso (DVD), CSO -> .iso.
    Anything else is returned unchanged."""
    low = image.lower()
    base = os.path.join(tmp, os.path.splitext(os.path.basename(image))[0])
    if low.endswith(".chd"):
        chdman = _tool("chdman")
        if not chdman:
            raise PatchError("Patching a .chd needs chdman.exe (from MAME), which is missing.")
        progress("Unpacking the CHD…")
        r = subprocess.run([chdman, "extractcd", "-i", image, "-o", base + ".cue", "-f"],
                           capture_output=True, text=True, creationflags=NO_WINDOW)
        if r.returncode == 0:
            return base + ".cue"
        for cmd in ("extractdvd", "extracthd", "extractraw"):  # DVD images (PS2 / PSP)
            r = subprocess.run([chdman, cmd, "-i", image, "-o", base + ".iso", "-f"],
                               capture_output=True, text=True, creationflags=NO_WINDOW)
            if r.returncode == 0:
                return base + ".iso"
        raise PatchError("chdman couldn't unpack that CHD.")
    if low.endswith(".cso"):
        maxcso = _tool("maxcso")
        if not maxcso:
            raise PatchError("Patching a .cso needs maxcso.exe, which is missing.")
        progress("Unpacking the CSO…")
        _run([maxcso, "--decompress", image, "-o", base + ".iso"], "CSO")
        return base + ".iso"
    return image


def _sheet_files(sheet):
    """The track files a .cue / .gdi names, in order."""
    text = open(sheet, encoding="utf-8", errors="replace").read()
    if sheet.lower().endswith(".cue"):
        return re.findall(r'^\s*FILE\s+"?(.+?)"?\s+\w+\s*$', text, re.M | re.I)
    files = []
    for line in text.splitlines()[1:]:  # "1 0 4 2352 track01.bin 0" (name may be quoted)
        m = re.match(r'\s*\d+\s+\d+\s+\d+\s+\d+\s+("([^"]+)"|(\S+))', line)
        if m:
            files.append(m.group(2) or m.group(3))
    return files


def _apply(src, patch, out):
    """Patch src into out (a new file)."""
    if patch.lower().endswith((".ips", ".ppf")):
        shutil.copyfile(src, out)
        patch_in_place(out, patch)
        return "Patched successfully."
    return apply_patch_file(src, patch, out)


def patch_disc(image, patch, out_dir, name, progress=lambda *a: None):
    """Patch a disc image into out_dir/name.<ext>. Returns (output path, message); for
    BIN/CUE and GDI the output is the new .cue / .gdi."""
    tmp = tempfile.mkdtemp(prefix="vibepatcher_disc_")
    try:
        src = unpack(image, tmp, progress)
        progress("Patching…")
        if not src.lower().endswith(SHEETS):
            ext = os.path.splitext(src)[1].lower() or ".iso"
            out = os.path.join(out_dir, name + ext)
            return out, _apply(src, patch, out)
        folder = os.path.dirname(src)
        files = _sheet_files(src)
        if not files:
            raise PatchError(f"No tracks listed in {os.path.basename(src)}")
        if src.lower().endswith(".cue"):
            target = files[0]  # the data track
        else:  # .gdi: the patch is for the game data, the largest track
            target = max(files, key=lambda f: os.path.getsize(os.path.join(folder, f)))
        sheet_text = open(src, encoding="utf-8", errors="replace").read()
        msg = ""
        for i, f in enumerate(files):
            ext = os.path.splitext(f)[1]
            new = f"{name}{ext}" if len(files) == 1 else f"{name} (Track {i + 1:02d}){ext}"
            path = os.path.join(out_dir, new)
            if f == target:
                msg = _apply(os.path.join(folder, f), patch, path)
            else:
                progress(f"Copying track {i + 1}…")
                shutil.copyfile(os.path.join(folder, f), path)
            # whole names only ("Track 1" mustn't touch "Track 10")
            sheet_text = re.sub(r'(?<![^\s"])' + re.escape(f) + r'(?![^\s"])',
                                new.replace("\\", "\\\\"), sheet_text)
        out = os.path.join(out_dir, name + os.path.splitext(src)[1].lower())
        with open(out, "w", encoding="utf-8") as fh:
            fh.write(sheet_text)
        return out, msg
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

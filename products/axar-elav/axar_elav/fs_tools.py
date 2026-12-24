"""Built-in file capabilities, confined to one sandbox folder. Works the same on Windows and Linux."""
from __future__ import annotations

import shutil
import uuid
from pathlib import Path, PurePosixPath, PureWindowsPath

from .capabilities import Capability, CapabilityError, Registry, Result, Risk

TRASH = ".elav-trash"


def _inside(root: Path, rel: str) -> Path:
    # Checked in both Windows and POSIX flavours, so a path means the same on every machine.
    win = PureWindowsPath(rel) if isinstance(rel, str) else None
    if (not isinstance(rel, str) or not rel or win.drive or win.root or PurePosixPath(rel).is_absolute()
            or ":" in rel):
        raise CapabilityError(f"tee peab olema suhteline: {rel!r}")
    p = (root / rel).resolve()
    if p != root and root not in p.parents:
        raise CapabilityError(f"tee on liivakastist väljas: {rel!r}")
    if TRASH in p.relative_to(root).parts:
        raise CapabilityError("prügikasti ei saa otse kasutada")
    return p


def register(reg: Registry, root: Path) -> None:
    root = root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    trash = root / TRASH

    def read(a: dict) -> Result:
        p = _inside(root, a.get("path", ""))
        if not p.is_file():
            raise CapabilityError(f"faili pole: {a.get('path')}")
        return Result(ok=True, output=p.read_text(encoding="utf-8"))

    def write(a: dict) -> Result:
        p = _inside(root, a.get("path", ""))
        before = p.read_text(encoding="utf-8") if p.is_file() else None
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(str(a.get("content", "")), encoding="utf-8")
        return Result(ok=True, output=f"kirjutatud {a['path']}",
                      undo={"capability": "_fs.restore", "args": {"path": a["path"], "content": before}})

    def listing(a: dict) -> Result:
        p = _inside(root, a.get("path", ".")) if a.get("path", ".") != "." else root
        if not p.is_dir():
            raise CapabilityError(f"kausta pole: {a.get('path')}")
        names = sorted(x.name + ("/" if x.is_dir() else "") for x in p.iterdir() if x.name != TRASH)
        return Result(ok=True, output=names)

    def to_trash(a: dict) -> Result:
        p = _inside(root, a.get("path", ""))
        if not p.exists():
            raise CapabilityError(f"pole olemas: {a.get('path')}")
        trash.mkdir(exist_ok=True)
        slot = uuid.uuid4().hex[:12]
        shutil.move(str(p), str(trash / slot))
        return Result(ok=True, output=f"prügikasti: {a['path']}",
                      undo={"capability": "_fs.untrash", "args": {"path": a["path"], "slot": slot}})

    def delete_permanent(a: dict) -> Result:
        p = _inside(root, a.get("path", ""))
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
        else:
            raise CapabilityError(f"pole olemas: {a.get('path')}")
        return Result(ok=True, output=f"jäädavalt kustutatud: {a['path']}")

    def restore(a: dict) -> Result:
        p = _inside(root, a["path"])
        if a.get("content") is None:
            if p.exists():
                p.unlink()
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(a["content"], encoding="utf-8")
        return Result(ok=True, output=f"taastatud {a['path']}")

    def untrash(a: dict) -> Result:
        p = _inside(root, a["path"])
        src = trash / a["slot"]
        if not src.exists():
            raise CapabilityError("prügikastis pole enam")
        p.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(p))
        return Result(ok=True, output=f"prügikastist tagasi: {a['path']}")

    reg.add(Capability("fs.read", "Loe tekstifail liivakastist", Risk.SAFE, {"path": "suhteline tee"}, {"api": read}))
    reg.add(Capability("fs.write", "Kirjuta tekstifail liivakasti (saab tagasi võtta)", Risk.CAREFUL,
                       {"path": "suhteline tee", "content": "tekst"}, {"api": write}))
    reg.add(Capability("fs.list", "Näita kausta sisu", Risk.SAFE, {"path": "suhteline tee või ."}, {"api": listing}))
    reg.add(Capability("fs.trash", "Vii fail prügikasti (saab tagasi võtta)", Risk.CAREFUL,
                       {"path": "suhteline tee"}, {"api": to_trash}))
    reg.add(Capability("fs.delete_permanent", "Kustuta jäädavalt (tagasi ei saa)", Risk.DELETE,
                       {"path": "suhteline tee"}, {"api": delete_permanent}))
    reg.add(Capability("_fs.restore", "sisemine: taasta faili sisu", Risk.SAFE, implementations={"api": restore},
                       internal=True))
    reg.add(Capability("_fs.untrash", "sisemine: too prügikastist tagasi", Risk.SAFE, implementations={"api": untrash},
                       internal=True))

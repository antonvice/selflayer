"""Install Selflayer's small routing plugin into an existing Hermes profile."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

NAME = "whisperpunk-fast"
FILES = ("plugin.yaml","__init__.py")


def package(name=NAME):
    root=Path(__file__).resolve().parent.parent
    for parent in (root/"hermes",root/"integrations/hermes"):
        source=parent/name
        if all((source/file).is_file() for file in FILES):
            return source
    raise ValueError("Selflayer's Hermes plugin is missing from this build.")


def status(source, target):
    if all((target/file).is_file() and (target/file).read_bytes()==(source/file).read_bytes() for file in FILES):
        return "current"
    return "update available" if target.exists() else "missing"


def replace_file(target, content):
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as staged:
        path=Path(staged.name)
        try:
            staged.write(content)
            staged.flush()
            os.fsync(staged.fileno())
        except BaseException:
            path.unlink(missing_ok=True)
            raise
    try:
        os.replace(path,target)
    finally:
        path.unlink(missing_ok=True)


def install(source, home):
    from fcntl import flock, LOCK_EX
    target=home/"plugins"/source.name
    if not home.is_dir():
        raise ValueError("Set up Hermes or choose an existing profile with --home.")
    with (home/".whisperpunk-plugin.lock").open("a+b") as lock:
        flock(lock,LOCK_EX)
        if status(source,target)=="current":
            return target
        if target.is_symlink() or any((target/file).is_symlink() for file in FILES):
            raise ValueError("This Hermes plugin is a linked checkout. Its source can be updated at the link destination.")
        target.parent.mkdir(exist_ok=True)
        if not target.exists():
            with tempfile.TemporaryDirectory(dir=target.parent,prefix=".wp-plugin-") as tmp:
                staged=Path(tmp)/source.name
                staged.mkdir(mode=0o700)
                for name in FILES:
                    replace_file(staged/name,(source/name).read_bytes())
                staged.rename(target)
            return target
        # Keep the previous changed files for users who customized their installation.
        for name in FILES:
            content=(source/name).read_bytes()
            current=target/name
            if current.is_file():
                previous=current.read_bytes()
                if previous==content:
                    continue
                backup=home/"backups"/source.name
                backup.mkdir(parents=True,exist_ok=True,mode=0o700)
                replace_file(backup/name,previous)
            replace_file(current,content)
    return target


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--home",type=Path,default=Path(os.environ.get("HERMES_HOME") or Path.home()/".hermes"))
    parser.add_argument("--plugin", choices=(NAME,"selflayer-memory"), default=NAME)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument("--status",action="store_true",help="Compare installed files with this build")
    mode.add_argument("--copy-only",action="store_true",help="Install the files and keep the existing enablement setting")
    args=parser.parse_args()
    home=args.home.expanduser().resolve()
    source=package(args.plugin)
    if args.status:
        print(json.dumps({"plugin":args.plugin,"files":status(source,home/"plugins"/args.plugin)}))
        return
    target=install(source,home)
    if status(source,target)!="current":
        raise ValueError("The installed plugin did not match this Selflayer build.")
    if not args.copy_only:
        hermes=shutil.which("hermes") or str(Path.home()/".local/bin/hermes")
        if not os.access(hermes,os.X_OK):
            raise ValueError("Plugin files installed. Enable the plugin with the Hermes CLI for this profile.")
        subprocess.run([hermes,"plugins","enable",args.plugin],env={**os.environ,"HERMES_HOME":str(home)},check=True)
    print("Selflayer plugin installed in",target)


if __name__=="__main__":
    try:
        main()
    except (OSError,ValueError,subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))

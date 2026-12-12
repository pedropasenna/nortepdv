#!/usr/bin/env python3
"""Entrypoint Docker seguro: garante permissão de escrita em /app/data e baixa privilégios para 'nortepdv'."""

from __future__ import annotations

import os
import pwd
import sys
from pathlib import Path


def _ensure_data_dirs_and_drop_privs() -> None:
    data_root = Path(os.getenv("PDV_DATA_DIR", "/app/data"))
    subdirs = [data_root, data_root / "xml", data_root / "danfe", data_root / "backups", data_root / "certs"]
    for d in subdirs:
        d.mkdir(parents=True, exist_ok=True)

    if hasattr(os, "geteuid") and os.geteuid() == 0:
        pw = pwd.getpwnam("nortepdv")
        uid, gid = pw.pw_uid, pw.pw_gid
        for root, dirs, files in os.walk(data_root):
            try:
                os.chown(root, uid, gid)
            except OSError:
                pass
            for name in dirs + files:
                try:
                    os.chown(os.path.join(root, name), uid, gid)
                except OSError:
                    pass
        os.initgroups(pw.pw_name, gid)
        os.setgid(gid)
        os.setuid(uid)


def main() -> None:
    _ensure_data_dirs_and_drop_privs()
    port = os.getenv("PORT", "8000")
    cmd = ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", str(port)]
    if len(sys.argv) > 1:
        cmd = sys.argv[1:]
    os.execvp(cmd[0], cmd)


if __name__ == "__main__":
    main()

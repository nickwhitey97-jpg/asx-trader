#!/usr/bin/env python3
"""Copy common/asxlib.py into every skill folder so each folder works on its own."""

import glob
import os
import shutil

ROOT = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(ROOT, "common", "asxlib.py")

for folder in sorted(glob.glob(os.path.join(ROOT, "asx-*"))):
    if any(f.endswith(".py") for f in os.listdir(folder)):
        shutil.copyfile(SRC, os.path.join(folder, "asxlib.py"))
        print("asxlib.py ->", os.path.basename(folder))

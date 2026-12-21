"""Test package.

Run the whole suite from the project root:

    python -m unittest discover -s tests -t .

Importing this package first points DATABASE_PATH at a throw-away file, so a
test can never write to the real db.sqlite3.
"""
import os
import tempfile

_suite_dir = tempfile.TemporaryDirectory(prefix="alibot-suite-")
os.environ["DATABASE_PATH"] = os.path.join(_suite_dir.name, "suite.sqlite3")

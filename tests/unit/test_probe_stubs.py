import argparse
import os

import amd_probe

STUB = '''"""
module doc
"""
from __future__ import annotations
import typing

class AlShell(AlObject):
    """
    A shell.
    """
    def first_trim_region(self) -> AlTrimRegion:
        """Return the first region."""
    @typing.overload
    def copy(self, a: int) -> None:
        """
        long
        doc
        """
        ...
    @property
    def name(self) -> str: ...

def retrieve(file_name: str) -> int:
    """
    doc
    """
'''


def test_compact_stubs_keeps_only_signatures():
    out = amd_probe.compact_stubs(STUB)
    assert out == [
        "from __future__ import annotations",
        "import typing",
        "class AlShell(AlObject):",
        " def first_trim_region(self) -> AlTrimRegion:",
        " @overload",
        " def copy(self, a: int) -> None:",
        " @property",
        " def name(self) -> str",
        "def retrieve(file_name: str) -> int:",
    ]


def test_write_stub_parts_splits_under_limit(tmp_path):
    sd = tmp_path / "stubs" / "alias_api_om"
    sd.mkdir(parents=True)
    body = STUB + "".join("def f%d(a: int, b: float) -> list[float]: ...\n" % i for i in range(4000))
    (sd / "__init__.pyi").write_text(body, encoding="utf-8")
    ex = tmp_path / "open_model.py"
    ex.write_text("status = set_license_information(\n    product_key,\n\n    product_version,\n)\n", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()
    (out / "stubs_part99.txt").write_text("old", encoding="utf-8")
    args = argparse.Namespace(out=str(out), max_kb=20)
    paths = amd_probe.write_stub_parts(args, {"stubs": [str(sd)], "open_model": [str(ex)]})
    assert len(paths) > 1 and not (out / "stubs_part99.txt").exists()
    text = ""
    for p in paths:
        assert os.path.getsize(p) <= 20 * 1024
        text += open(p, encoding="utf-8").read()
    assert "product_version," in text and "def f3999(a: int, b: float) -> list[float]" in text
    assert "part 1/%d" % len(paths) in text
    assert amd_probe.write_stub_parts(args, {}) == [] and not os.path.exists(paths[0])

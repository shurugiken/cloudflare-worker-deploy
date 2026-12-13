import base64
import os
from pathlib import Path, PurePath
import subprocess
import sys

import pytest

from build_worker import main


BUILDER = Path(__file__).resolve().parents[1] / "build_worker.py"


def build_page(page, reference):
    html = page / "index.html"
    html.write_text(reference, encoding="utf-8")
    worker = page / "worker.mjs"
    result = subprocess.run(
        [sys.executable, "-B", str(BUILDER), "--html", str(html), "--out",
         str(worker), "--inline-assets"],
        capture_output=True, text=True, check=False,
    )
    return result, worker


@pytest.mark.parametrize("kind", ["relative", "absolute", "root-relative", "symlink"])
def test_build_rejects_outside_asset(tmp_path, kind):
    page = tmp_path / "site"
    page.mkdir()
    private = tmp_path / "private.txt"
    private.write_text("test-private-content", encoding="utf-8")
    if kind == "relative":
        reference = "../private.txt?version=1#anchor"
    elif kind == "absolute":
        reference = private.as_posix()
    elif kind == "root-relative":
        reference = private.as_posix().split(":", 1)[-1]
    else:
        outside = tmp_path / "outside"
        outside.mkdir()
        private.rename(outside / private.name)
        link = page / "linked"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError as error:
            if os.name != "nt" or error.winerror != 1314:
                raise
            # Windows directory junctions also redirect path resolution.
            result = subprocess.run(
                ["cmd", "/d", "/c", "mklink", "/J", str(link), str(outside)],
                capture_output=True, text=True, check=False,
            )
            assert result.returncode == 0, result.stderr
        reference = "linked/private.txt"

    result, worker = build_page(page, f'<img src="{reference}">')
    assert result.returncode != 0
    assert reference in result.stderr
    assert "outside" in result.stderr
    assert not worker.exists()


def test_build_uses_python_38_path_api(tmp_path, monkeypatch):
    (tmp_path / "style.css").write_bytes(b"body {}")
    html = tmp_path / "index.html"
    html.write_text('<link href="style.css">', encoding="utf-8")
    worker = tmp_path / "worker.mjs"
    with monkeypatch.context() as patch:
        patch.delattr(PurePath, "is_relative_to", raising=False)
        main(["--html", str(html), "--out", str(worker), "--inline-assets"])
    assert "data:text/css;base64," in worker.read_text(encoding="utf-8")


def test_build_reports_reference_when_resolution_fails(tmp_path, monkeypatch):
    html = tmp_path / "index.html"
    html.write_text('<img src="loop.png">', encoding="utf-8")
    worker = tmp_path / "worker.mjs"
    resolve = Path.resolve

    def resolve_asset(path, *args, **kwargs):
        if path.name == "loop.png":
            raise RuntimeError("Symlink loop")
        return resolve(path, *args, **kwargs)

    monkeypatch.setattr(Path, "resolve", resolve_asset)
    with pytest.raises(SystemExit, match="could not resolve asset reference: loop.png"):
        main(["--html", str(html), "--out", str(worker), "--inline-assets"])
    assert not worker.exists()


def test_build_preserves_supported_asset_references(tmp_path):
    (tmp_path / "style.css").write_bytes(b"body {}")
    html = (
        '<link href="style.css?v=1#test"><img src="https://example.com/a.png">'
        '<img src="data:image/png;base64,AAAA"><img src="/missing-test-fixture.png">'
    )
    result, worker = build_page(tmp_path, html)
    assert result.returncode == 0, result.stderr
    output = worker.read_text(encoding="utf-8")
    encoded = base64.b64encode(b"body {}").decode("ascii")
    assert f'data:text/css;base64,{encoded}' in output
    for reference in ("https://example.com/a.png", "data:image/png;base64,AAAA",
                      "/missing-test-fixture.png"):
        assert f'"{reference}"' in output

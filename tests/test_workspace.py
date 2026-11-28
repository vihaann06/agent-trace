import os

import pytest

from agentrace.core.artifacts import UnsafePathError, Workspace, diff_hashes, guess_media_type


def test_scan_hashes_and_ignores(tmp_path):
    ws = Workspace(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "a.csv").write_text("x,y\n1,2\n")
    (tmp_path / "img.png").write_bytes(b"\x89PNG\x00\x01")
    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "HEAD").write_text("ref")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "i.js").write_text("x")
    (tmp_path / ".env").write_text("SECRET=1")
    (tmp_path / "key.pem").write_text("-----")
    scan = ws.scan()
    assert set(scan) == {"data/a.csv", "img.png"}
    assert scan["img.png"].size_bytes == 6


def test_custom_ignore(tmp_path):
    ws = Workspace(tmp_path, ignore=["*.log"])
    (tmp_path / "a.log").write_text("x")
    (tmp_path / "b.txt").write_text("x")
    assert set(ws.scan()) == {"b.txt"}


def test_symlinks_are_not_followed(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("s")
    root = tmp_path / "ws"
    ws = Workspace(root)
    os.symlink(outside, root / "linkdir")
    os.symlink(outside / "secret.txt", root / "link.txt")
    assert ws.scan() == {}
    with pytest.raises(UnsafePathError):
        ws.resolve("linkdir/secret.txt")
    with pytest.raises(UnsafePathError):
        ws.resolve("link.txt")


@pytest.mark.parametrize("bad", ["../x", "a/../../x", "/etc/passwd", "", ".", "a\x00b"])
def test_rejects_unsafe_paths(tmp_path, bad):
    ws = Workspace(tmp_path)
    with pytest.raises(UnsafePathError):
        ws.resolve(bad)


def test_resolve_normalizes(tmp_path):
    ws = Workspace(tmp_path)
    assert ws.resolve("a/./b/../c.txt") == "a/c.txt"
    assert ws.resolve(str(ws.root / "x" / "y.txt")) == "x/y.txt"
    assert ws.resolve(os.path.join(os.path.abspath(tmp_path), "z.txt")) == "z.txt"


def test_diff_hashes():
    d = diff_hashes({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "9", "d": "4"})
    assert (d.created, d.modified, d.deleted) == (["d"], ["b"], ["c"])
    assert d.changed


def test_media_types():
    assert guess_media_type("x.csv") == "text/csv"
    assert guess_media_type("x.json") == "application/json"
    assert guess_media_type("x.unknownext") == "application/octet-stream"

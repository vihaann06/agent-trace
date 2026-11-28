import pytest

from agentrace.storage.blobs import BlobStore, sha256_bytes


def test_put_get_roundtrip_and_hash(tmp_path):
    store = BlobStore(tmp_path / "blobs")
    data = b"\x00\x01binary\xffdata"
    h = store.put(data)
    assert h == sha256_bytes(data)
    assert store.get(h) == data
    assert store.exists(h)


def test_deduplication(tmp_path):
    store = BlobStore(tmp_path / "blobs")
    h1 = store.put(b"same")
    h2 = store.put(b"same")
    assert h1 == h2
    files = [p for p in (tmp_path / "blobs").rglob("*") if p.is_file()]
    assert len(files) == 1


def test_rejects_malformed_hash(tmp_path):
    store = BlobStore(tmp_path / "blobs")
    with pytest.raises(ValueError):
        store.get("../../etc/passwd")
    with pytest.raises(KeyError):
        store.get("0" * 64)

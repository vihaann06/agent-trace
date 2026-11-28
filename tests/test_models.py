from agentrace.models import (
    ARTIFACT_EDGES,
    DEFAULT_SLICE_EDGES,
    Checkpoint,
    CheckpointPosition,
    EdgeType,
    ManifestEntry,
    WorkspaceManifest,
    new_id,
    utcnow,
)


def test_ids_are_prefixed_and_unique():
    ids = {new_id("evt") for _ in range(1000)}
    assert len(ids) == 1000
    assert all(i.startswith("evt_") for i in ids)


def test_default_slice_excludes_sequential():
    assert EdgeType.SEQUENTIAL not in DEFAULT_SLICE_EDGES
    assert ARTIFACT_EDGES <= DEFAULT_SLICE_EDGES


def test_checkpoint_roundtrip_json():
    ckpt = Checkpoint(
        checkpoint_id=new_id("ckpt"),
        run_id="run_x",
        boundary_event_id="evt_y",
        position=CheckpointPosition.BEFORE,
        sequence_number=3,
        agent_state={"step": 2, "messages": [{"role": "user", "content": "hi"}]},
        workspace_manifest=WorkspaceManifest(
            entries={"a.txt": ManifestEntry(content_hash="ab" * 32, size_bytes=3, mode=0o644)}
        ),
        created_at=utcnow(),
    )
    again = Checkpoint.model_validate_json(ckpt.model_dump_json())
    assert again == ckpt
    assert again.workspace_manifest.hashes() == {"a.txt": "ab" * 32}

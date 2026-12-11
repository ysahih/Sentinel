from httpx import AsyncClient

from tests.conftest import PACKS_DIR

PRO = PACKS_DIR / "qhse/data/procedure/PRO-SST-02-consignation-loto.docx"


async def _upload(
    api: AsyncClient, name: str, content: bytes, doc_type: str = "note", pack: str = "dummy"
) -> tuple[int, dict]:  # type: ignore[type-arg]
    resp = await api.post(
        f"/packs/{pack}/documents",
        files={"file": (name, content, "application/octet-stream")},
        data={"document_type": doc_type},
    )
    return resp.status_code, resp.json()


async def test_upload_list_get_delete(api: AsyncClient) -> None:
    code, body = await _upload(api, PRO.name, PRO.read_bytes(), "procedure", "qhse")
    assert code == 201
    assert body["outcome"] == "created"
    doc = body["document"]
    assert (doc["format"], doc["language"], doc["extraction_status"]) == (
        "docx",
        "fr",
        "not_applicable",
    )

    code, again = await _upload(api, PRO.name, PRO.read_bytes(), "procedure", "qhse")
    assert (code, again["outcome"], again["document"]["id"]) == (200, "unchanged", doc["id"])

    listed = (await api.get("/packs/qhse/documents")).json()
    assert [d["id"] for d in listed] == [doc["id"]]
    assert (
        await api.get("/packs/qhse/documents", params={"document_type": "regulation"})
    ).json() == []
    assert (await api.get("/packs/it-ops/documents")).json() == []

    assert (await api.get(f"/packs/qhse/documents/{doc['id']}")).json()["id"] == doc["id"]
    assert (await api.get(f"/packs/it-ops/documents/{doc['id']}")).status_code == 404

    assert (await api.delete(f"/packs/qhse/documents/{doc['id']}")).status_code == 204
    assert (await api.delete(f"/packs/qhse/documents/{doc['id']}")).status_code == 404
    assert (await api.get(f"/packs/qhse/documents/{doc['id']}")).status_code == 404


async def test_upload_with_extraction(api: AsyncClient) -> None:
    code, body = await _upload(api, "n.md", b"# Groceries\n\nBuy milk")
    assert code == 201
    assert body["document"]["extracted"] == {"topic": "groceries", "priority": 1}


async def test_upload_rejections(api: AsyncClient) -> None:
    code, body = await _upload(api, "x.exe", b"MZ")
    assert (code, body["error"]["code"]) == (422, "unsupported_document")
    code, body = await _upload(api, "x.md", b"x", doc_type="invoice")
    assert (code, body["error"]["code"]) == (422, "validation_failed")
    code, body = await _upload(api, "big.md", b"a " * (600 * 1024))
    assert (code, body["error"]["code"]) == (413, "payload_too_large")
    code, body = await _upload(api, "x.md", b"x", pack="nope")
    assert code == 404
    resp = await api.post("/packs/dummy/documents", data={"document_type": "note"})
    assert resp.status_code == 422


async def test_path_in_filename_is_stripped(api: AsyncClient) -> None:
    code, body = await _upload(api, "../../etc/notes.md", b"# T\n\nbody")
    assert code == 201
    assert body["document"]["source_name"] == "notes.md"

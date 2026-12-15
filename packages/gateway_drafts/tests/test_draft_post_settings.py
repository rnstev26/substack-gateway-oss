"""Post settings and tags on drafts.

The Substack key names here were captured from the web editor's own requests
(2026-12-15), not guessed: SEO Options save `search_engine_title` and
`search_engine_description`, Post URL saves `slug`, and the Social preview saves
`social_title`, `description` and `cover_image`, all on PUT /drafts/{id}. Tags
go through /publication/post-tag and /post/{id}/tag/{tag_uuid}.
"""

from __future__ import annotations

from typing import Any

import pytest

from gateway_drafts.models.substack import SubstackDraft
from gateway_drafts.schemas import (
    CreateDraftRequest,
    DraftResponse,
    UpdateDraftRequest,
)
from gateway_drafts.service import DraftsService

FAMILY = "31fe3a72-608b-4039-8701-88e552d6cf1f"
PATTERNS = "1e66c4bf-bc6e-484b-9c2f-b256b62ad1e5"


class _Resp:
    def __init__(self, payload: object) -> None:
        self._p = payload

    def json(self) -> object:
        return self._p


class _FakePub:
    """A publication with two tags; records every write."""

    def __init__(self, linked: list[str] | None = None) -> None:
        self.tags: list[dict[str, Any]] = [
            {"id": FAMILY, "name": "family", "slug": "family", "hidden": False},
            {"id": PATTERNS, "name": "patterns", "slug": "patterns", "hidden": False},
        ]
        self.linked = list(linked or [])
        self.calls: list[tuple[str, str, Any]] = []

    async def get(self, path: str, **_: Any) -> _Resp:
        self.calls.append(("GET", path, None))
        if path == "publication/post-tag":
            return _Resp(self.tags)
        if path.endswith("/tag"):
            return _Resp([{"id": "x", "post_tag_id": t} for t in self.linked])
        return _Resp({"draft_title": "t"})

    async def post(self, path: str, json: Any = None) -> _Resp:
        self.calls.append(("POST", path, json))
        if path == "publication/post-tag":
            tag = {"id": "new-uuid", "name": json["name"], "slug": None}
            self.tags.append(tag)
            return _Resp(tag)
        if path == "drafts":
            return _Resp({"id": 7, "uuid": "u"})
        self.linked.append(path.rsplit("/", 1)[1])
        return _Resp({})

    async def put(self, path: str, json: dict[str, Any]) -> _Resp:
        self.calls.append(("PUT", path, json))
        return _Resp(json)

    async def delete(self, path: str) -> _Resp:
        self.calls.append(("DELETE", path, None))
        self.linked.remove(path.rsplit("/", 1)[1])
        return _Resp({})


class _FakeSub:
    async def get_own_id(self) -> int:
        return 1


def _service(pub: _FakePub) -> DraftsService:
    return DraftsService(pub, _FakeSub())  # ty: ignore[invalid-argument-type]


def _writes(pub: _FakePub) -> list[tuple[str, str, Any]]:
    return [c for c in pub.calls if c[0] != "GET"]


@pytest.mark.anyio
async def test_update_maps_settings_to_editor_keys() -> None:
    pub = _FakePub()
    await _service(pub).update_draft(
        5,
        {
            "cover_image": "https://img/c.jpg",
            "seo_title": "S",
            "seo_description": "D",
            "slug": "my-slug",
            "social_title": "ST",
            "social_description": "SD",
        },
    )
    assert _writes(pub) == [
        (
            "PUT",
            "drafts/5",
            {
                "cover_image": "https://img/c.jpg",
                "search_engine_title": "S",
                "search_engine_description": "D",
                "slug": "my-slug",
                "social_title": "ST",
                "description": "SD",
            },
        )
    ]


@pytest.mark.anyio
async def test_update_sends_only_provided_settings() -> None:
    pub = _FakePub()
    await _service(pub).update_draft(5, {"slug": "only-this"})
    assert _writes(pub) == [("PUT", "drafts/5", {"slug": "only-this"})]


@pytest.mark.anyio
async def test_add_existing_tag_case_insensitively_and_create_missing() -> None:
    pub = _FakePub()
    names = await _service(pub).set_draft_tags(5, add=["Family", "inner  work"])
    assert _writes(pub) == [
        ("POST", f"post/5/tag/{FAMILY}", None),
        ("POST", "publication/post-tag", {"name": "inner work"}),
        ("POST", "post/5/tag/new-uuid", None),
    ]
    assert names == ["family", "inner work"]


@pytest.mark.anyio
async def test_adding_a_tag_already_on_the_draft_is_a_no_op() -> None:
    pub = _FakePub(linked=[FAMILY])
    names = await _service(pub).set_draft_tags(5, add=["family"])
    assert _writes(pub) == []
    assert names == ["family"]


@pytest.mark.anyio
async def test_remove_tag_and_ignore_one_not_on_the_draft() -> None:
    pub = _FakePub(linked=[FAMILY, PATTERNS])
    names = await _service(pub).set_draft_tags(5, remove=["patterns", "unknown"])
    assert _writes(pub) == [("DELETE", f"post/5/tag/{PATTERNS}", None)]
    assert names == ["family"]


@pytest.mark.anyio
async def test_same_tag_added_and_removed_is_refused_before_any_write() -> None:
    pub = _FakePub()
    with pytest.raises(ValueError, match="both added and removed"):
        await _service(pub).set_draft_tags(5, add=["family"], remove=["Family"])
    assert pub.calls == []


@pytest.mark.anyio
async def test_get_draft_tags_resolves_names() -> None:
    pub = _FakePub(linked=[PATTERNS])
    assert await _service(pub).get_draft_tags(5) == ["patterns"]


@pytest.mark.anyio
async def test_get_draft_tags_skips_the_tag_list_when_none_are_linked() -> None:
    pub = _FakePub()
    assert await _service(pub).get_draft_tags(5) == []
    assert [c[1] for c in pub.calls] == ["post/5/tag"]


@pytest.mark.anyio
async def test_create_applies_settings_then_tags_after_the_post() -> None:
    pub = _FakePub()
    draft = await _service(pub).create_draft(
        title="T",
        settings={"slug": "s", "seo_title": None},
        tags=["family"],
    )
    assert draft.id == 7
    assert [(m, p) for m, p, _ in _writes(pub)] == [
        ("POST", "drafts"),
        ("PUT", "drafts/7"),
        ("POST", f"post/7/tag/{FAMILY}"),
    ]
    assert _writes(pub)[1][2] == {"slug": "s"}


@pytest.mark.anyio
async def test_create_without_settings_or_tags_makes_one_call() -> None:
    pub = _FakePub()
    await _service(pub).create_draft(title="T")
    assert [(m, p) for m, p, _ in _writes(pub)] == [("POST", "drafts")]


def test_draft_response_reads_settings_back_under_gateway_names() -> None:
    draft = SubstackDraft.model_validate(
        {
            "draft_title": "T",
            "cover_image": "https://img/c.jpg",
            "search_engine_title": "S",
            "search_engine_description": "D",
            "slug": "my-slug",
            "social_title": "ST",
            "description": "SD",
        }
    )
    out = DraftResponse.from_substack(draft, tags=["family"])
    assert out.cover_image == "https://img/c.jpg"
    assert out.seo_title == "S"
    assert out.seo_description == "D"
    assert out.slug == "my-slug"
    assert out.social_title == "ST"
    assert out.social_description == "SD"
    assert out.tags == ["family"]


def test_update_request_provided_updates_includes_settings() -> None:
    req = UpdateDraftRequest(title="T", slug="s", add_tags=["family"])
    assert req.provided_updates() == {"title": "T", "slug": "s"}


def test_create_request_provided_settings_ignores_unset() -> None:
    req = CreateDraftRequest(title="T", seo_title="S")
    assert req.provided_settings() == {"seo_title": "S"}

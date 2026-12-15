from __future__ import annotations

import json
import logging
from datetime import UTC, datetime

from gateway_core.client.publication import PublicationClient
from gateway_core.client.substack import SubstackClient
from gateway_drafts._cursor import decode_offset, encode_offset
from gateway_drafts.converters.draft_body_resolver import resolve_draft_body
from gateway_drafts.converters.markdown import markdown_to_draft_doc
from gateway_drafts.models.substack import (
    SubstackAiDetection,
    SubstackDraft,
    SubstackDraftByline,
    SubstackDraftCreated,
    SubstackDraftPayload,
    SubstackDraftSummary,
    SubstackPostTag,
    SubstackPostTagLink,
    SubstackPrepublish,
    SubstackScheduledRelease,
    SubstackUpdateDraftPayload,
)

_log = logging.getLogger(__name__)


def to_trigger_at(value: str | datetime) -> str:
    """Normalize a datetime or ISO-8601 string to Substack's UTC trigger format."""
    dt = (
        value
        if isinstance(value, datetime)
        else datetime.fromisoformat(value.replace("Z", "+00:00"))
    )
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.000Z")


_UPDATE_FIELD_MAP = {
    "title": "draft_title",
    "subtitle": "draft_subtitle",
    "body": "draft_body",
    # Post settings. Keys measured from the Substack web editor's PUT /drafts/{id}
    # (2026-12-15): SEO Options -> search_engine_*, Post URL -> slug,
    # Social preview -> social_title, description, cover_image.
    "cover_image": "cover_image",
    "seo_title": "search_engine_title",
    "seo_description": "search_engine_description",
    "slug": "slug",
    "social_title": "social_title",
    "social_description": "description",
}

SETTINGS_FIELDS = (
    "cover_image",
    "seo_title",
    "seo_description",
    "slug",
    "social_title",
    "social_description",
)


def _tag_key(name: str) -> str:
    return " ".join(name.split()).casefold()


class DraftConflictError(RuntimeError):
    """The draft changed upstream since the caller last read it."""

    def __init__(self, draft_id: int, current: str | None) -> None:
        self.draft_id = draft_id
        self.current = current
        super().__init__(
            f"Draft {draft_id} changed since it was read (now {current}); "
            "fetch it again before updating."
        )


class DraftsService:
    def __init__(self, pub: PublicationClient, sub: SubstackClient) -> None:
        self._pub = pub
        self._sub = sub

    async def _build_body(self, markdown: str) -> str:
        doc = markdown_to_draft_doc(markdown)
        doc = await resolve_draft_body(doc, self._pub)
        return json.dumps(doc, ensure_ascii=False)

    async def list_drafts(
        self,
        cursor: str | None = None,
        limit: int = 10,
    ) -> tuple[list[SubstackDraftSummary], str | None]:
        """GET /post_management/drafts — cursor-paginated drafts, newest first.

        Returns (items, next_cursor). `next_cursor` is None when no further
        pages remain.
        """
        offset = decode_offset(cursor) if cursor else 0
        _log.debug("Listing drafts offset=%d limit=%d", offset, limit)
        r = await self._pub.get(
            "post_management/drafts",
            params={
                "offset": offset,
                "limit": limit,
                "order_by": "draft_updated_at",
                "order_direction": "desc",
            },
        )
        data = r.json()
        raw_items = data.get("posts", []) if isinstance(data, dict) else data
        drafts = [SubstackDraftSummary.model_validate(d) for d in raw_items]
        total = data.get("total") if isinstance(data, dict) else None
        consumed = offset + len(drafts)
        has_more = len(drafts) == limit and (total is None or consumed < total)
        next_cursor = encode_offset(consumed) if has_more else None
        _log.debug("Got %d drafts (next=%s)", len(drafts), next_cursor)
        return drafts, next_cursor

    async def get_draft(self, draft_id: int) -> SubstackDraft:
        """GET /drafts/{draft_id}."""
        _log.debug("Fetching draft id=%d", draft_id)
        r = await self._pub.get(f"drafts/{draft_id}")
        return SubstackDraft.model_validate(r.json())

    async def update_draft(
        self,
        draft_id: int,
        updates: dict[str, str | None],
        expected_updated_at: str | None = None,
    ) -> SubstackDraft:
        """PUT /drafts/{draft_id} — update only the provided fields.

        When `expected_updated_at` is set, the draft is fetched first and the
        update is refused with `DraftConflictError` (no PUT sent) unless its
        `draft_updated_at` equals the expected value exactly.
        """
        _log.debug("Updating draft id=%d fields=%s", draft_id, list(updates))
        if expected_updated_at is not None:
            current = (await self.get_draft(draft_id)).draft_updated_at
            if current != expected_updated_at:
                raise DraftConflictError(draft_id, current)
        payload_kwargs: dict[str, str | None] = {}
        for name, value in updates.items():
            if name == "body" and value is not None:
                value = await self._build_body(value)
            payload_kwargs[_UPDATE_FIELD_MAP[name]] = value
        payload = SubstackUpdateDraftPayload(**payload_kwargs)
        r = await self._pub.put(
            f"drafts/{draft_id}",
            json=payload.model_dump(exclude_unset=True),
        )
        return SubstackDraft.model_validate(r.json())

    async def delete_draft(self, draft_id: int) -> None:
        """DELETE /drafts/{draft_id}."""
        _log.debug("Deleting draft id=%d", draft_id)
        await self._pub.delete(f"drafts/{draft_id}")
        _log.debug("Deleted draft id=%d", draft_id)

    async def create_draft(
        self,
        title: str | None = None,
        subtitle: str | None = None,
        body: str | None = None,
        audience: str = "everyone",
        settings: dict[str, str | None] | None = None,
        tags: list[str] | None = None,
    ) -> SubstackDraftCreated:
        """POST /drafts — create a new draft, resolving the caller's user ID first.

        Post settings and tags are applied after the create, the way the web
        editor does it: a PUT for the settings, then one call per tag.
        """
        _log.debug("Creating draft title=%r", title)
        user_id = await self._sub.get_own_id()
        payload = SubstackDraftPayload(
            draft_title=title or "",
            draft_subtitle=subtitle or "",
            draft_body=(await self._build_body(body)) if body else "",
            draft_bylines=[SubstackDraftByline(id=user_id)],
            audience=audience,
        )
        r = await self._pub.post("drafts", json=payload.model_dump())
        draft = SubstackDraftCreated.model_validate(r.json())
        _log.debug("Created draft id=%d uuid=%s", draft.id, draft.uuid)
        provided: dict[str, str | None] = {
            k: v for k, v in (settings or {}).items() if v is not None
        }
        if provided:
            await self.update_draft(draft.id, provided)
        if tags:
            await self.set_draft_tags(draft.id, add=tags)
        return draft

    async def list_publication_tags(self) -> list[SubstackPostTag]:
        """GET /publication/post-tag — every tag the publication has."""
        r = await self._pub.get("publication/post-tag")
        return [SubstackPostTag.model_validate(t) for t in r.json()]

    async def get_draft_tags(self, draft_id: int) -> list[str]:
        """GET /post/{draft_id}/tag, resolved to tag names in publication order."""
        r = await self._pub.get(f"post/{draft_id}/tag")
        linked = {SubstackPostTagLink.model_validate(t).post_tag_id for t in r.json()}
        if not linked:
            return []
        return [t.name for t in await self.list_publication_tags() if t.id in linked]

    async def set_draft_tags(
        self,
        draft_id: int,
        add: list[str] | None = None,
        remove: list[str] | None = None,
    ) -> list[str]:
        """Add and remove tags on a draft by name; return its tag names after.

        Names match case-insensitively. A tag to add that the publication does
        not have yet is created (POST /publication/post-tag), as the editor's
        "Create" option does. Adding a tag already on the draft and removing
        one it does not carry are no-ops.
        """
        add = [n for n in (add or []) if n.strip()]
        remove = [n for n in (remove or []) if n.strip()]
        clash = {_tag_key(n) for n in add} & {_tag_key(n) for n in remove}
        if clash:
            raise ValueError(f"Tags both added and removed: {sorted(clash)}")
        by_key = {_tag_key(t.name): t for t in await self.list_publication_tags()}
        r = await self._pub.get(f"post/{draft_id}/tag")
        linked = {SubstackPostTagLink.model_validate(t).post_tag_id for t in r.json()}
        for name in add:
            tag = by_key.get(_tag_key(name))
            if tag is None:
                _log.debug("Creating publication tag %r", name)
                created = await self._pub.post(
                    "publication/post-tag", json={"name": " ".join(name.split())}
                )
                tag = SubstackPostTag.model_validate(created.json())
                by_key[_tag_key(tag.name)] = tag
            if tag.id not in linked:
                await self._pub.post(f"post/{draft_id}/tag/{tag.id}")
                linked.add(tag.id)
        for name in remove:
            tag = by_key.get(_tag_key(name))
            if tag is not None and tag.id in linked:
                await self._pub.delete(f"post/{draft_id}/tag/{tag.id}")
                linked.discard(tag.id)
        return [t.name for t in by_key.values() if t.id in linked]

    async def ai_detection(self, draft_id: int) -> SubstackAiDetection:
        """GET /drafts/{draft_id}/pangram_detection — Pangram AI-writing scan."""
        _log.debug("AI detection draft id=%d", draft_id)
        r = await self._pub.get(f"drafts/{draft_id}/pangram_detection")
        return SubstackAiDetection.model_validate(r.json())

    async def prepublish_draft(self, draft_id: int) -> SubstackPrepublish:
        """GET /drafts/{draft_id}/prepublish — editor pre-publish validation."""
        _log.debug("Prepublish check draft id=%d", draft_id)
        r = await self._pub.get(f"drafts/{draft_id}/prepublish")
        return SubstackPrepublish.model_validate(r.json())

    async def schedule_draft(
        self,
        draft_id: int,
        scheduled_at: str | datetime,
        post_audience: str = "everyone",
        email_audience: str = "everyone",
    ) -> SubstackScheduledRelease:
        """POST /drafts/{draft_id}/scheduled_release — schedule timed release."""
        release = SubstackScheduledRelease(
            trigger_at=to_trigger_at(scheduled_at),
            post_audience=post_audience,
            email_audience=email_audience,
        )
        _log.debug("Scheduling draft id=%d at=%s", draft_id, release.trigger_at)
        await self._pub.post(
            f"drafts/{draft_id}/scheduled_release",
            json=release.model_dump(),
        )
        return release

    async def unschedule_draft(self, draft_id: int) -> None:
        """DELETE /drafts/{draft_id}/scheduled_release — cancel scheduled release."""
        _log.debug("Unscheduling draft id=%d", draft_id)
        await self._pub.delete(f"drafts/{draft_id}/scheduled_release")

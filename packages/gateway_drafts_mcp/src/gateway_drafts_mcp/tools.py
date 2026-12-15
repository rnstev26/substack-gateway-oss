from __future__ import annotations

import base64
from typing import Any

from fastmcp.exceptions import ToolError

from gateway_drafts.converters.dialect.errors import DraftMarkdownError
from gateway_drafts.image import ImagesService, data_uri
from gateway_drafts.schemas import (
    AiDetectionResponse,
    CreateDraftResponse,
    DraftAudience,
    DraftResponse,
    DraftsListResponse,
    PrepublishResponse,
    ScheduleDraftResponse,
)
from gateway_drafts.service import DraftConflictError, DraftsService
from gateway_mcp_common.clients import _authenticated_clients


async def list_drafts(
    token: str | None = None,
    next: str | None = None,
) -> dict[str, Any]:
    async with _authenticated_clients(token) as (publication, substack):
        drafts, next_cursor = await DraftsService(publication, substack).list_drafts(
            cursor=next
        )
    return DraftsListResponse.from_substack(
        drafts, next_cursor=next_cursor
    ).model_dump()


async def get_draft(
    draft_id: int,
    token: str | None = None,
) -> dict[str, Any]:
    async with _authenticated_clients(token) as (publication, substack):
        service = DraftsService(publication, substack)
        draft = await service.get_draft(draft_id)
        tags = await service.get_draft_tags(draft_id)
    return DraftResponse.from_substack(draft, tags=tags).model_dump()


def _settings(**values: str | None) -> dict[str, str | None]:
    return {k: v for k, v in values.items() if v is not None}


async def create_draft(
    token: str | None = None,
    title: str | None = None,
    subtitle: str | None = None,
    body: str | None = None,
    audience: DraftAudience = "everyone",
    cover_image: str | None = None,
    seo_title: str | None = None,
    seo_description: str | None = None,
    slug: str | None = None,
    social_title: str | None = None,
    social_description: str | None = None,
    tags: list[str] | None = None,
) -> dict[str, Any]:
    try:
        async with _authenticated_clients(token) as (publication, substack):
            draft = await DraftsService(publication, substack).create_draft(
                title=title,
                subtitle=subtitle,
                body=body,
                audience=audience,
                settings=_settings(
                    cover_image=cover_image,
                    seo_title=seo_title,
                    seo_description=seo_description,
                    slug=slug,
                    social_title=social_title,
                    social_description=social_description,
                ),
                tags=tags,
            )
    except (DraftConflictError, DraftMarkdownError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    return CreateDraftResponse.from_substack(draft).model_dump()


async def update_draft(
    draft_id: int,
    token: str | None = None,
    title: str | None = None,
    subtitle: str | None = None,
    body: str | None = None,
    expected_updated_at: str | None = None,
    cover_image: str | None = None,
    seo_title: str | None = None,
    seo_description: str | None = None,
    slug: str | None = None,
    social_title: str | None = None,
    social_description: str | None = None,
    add_tags: list[str] | None = None,
    remove_tags: list[str] | None = None,
) -> dict[str, Any]:
    updates = _settings(
        title=title,
        subtitle=subtitle,
        body=body,
        cover_image=cover_image,
        seo_title=seo_title,
        seo_description=seo_description,
        slug=slug,
        social_title=social_title,
        social_description=social_description,
    )
    try:
        async with _authenticated_clients(token) as (publication, substack):
            service = DraftsService(publication, substack)
            if updates or expected_updated_at is not None:
                draft = await service.update_draft(
                    draft_id, updates, expected_updated_at=expected_updated_at
                )
            else:
                draft = await service.get_draft(draft_id)
            if add_tags or remove_tags:
                tags = await service.set_draft_tags(
                    draft_id, add=add_tags, remove=remove_tags
                )
            else:
                tags = await service.get_draft_tags(draft_id)
    except (DraftConflictError, DraftMarkdownError, ValueError) as exc:
        raise ToolError(str(exc)) from exc
    return DraftResponse.from_substack(draft, tags=tags).model_dump()


async def delete_draft(
    draft_id: int,
    token: str | None = None,
) -> str:
    async with _authenticated_clients(token) as (publication, substack):
        await DraftsService(publication, substack).delete_draft(draft_id)
    return f"Draft {draft_id} deleted successfully."


async def get_ai_detection(
    draft_id: int,
    token: str | None = None,
) -> dict[str, Any]:
    async with _authenticated_clients(token) as (publication, substack):
        result = await DraftsService(publication, substack).ai_detection(draft_id)
    return AiDetectionResponse.from_substack(result).model_dump()


async def check_draft(
    draft_id: int,
    token: str | None = None,
) -> dict[str, Any]:
    async with _authenticated_clients(token) as (publication, substack):
        result = await DraftsService(publication, substack).prepublish_draft(draft_id)
    return PrepublishResponse.from_substack(result).model_dump()


async def schedule_draft(
    draft_id: int,
    scheduled_at: str,
    token: str | None = None,
    post_audience: str = "everyone",
    email_audience: str = "everyone",
) -> dict[str, Any]:
    async with _authenticated_clients(token) as (publication, substack):
        release = await DraftsService(publication, substack).schedule_draft(
            draft_id,
            scheduled_at,
            post_audience=post_audience,
            email_audience=email_audience,
        )
    return ScheduleDraftResponse.from_substack(release).model_dump()


async def unschedule_draft(
    draft_id: int,
    token: str | None = None,
) -> str:
    async with _authenticated_clients(token) as (publication, substack):
        await DraftsService(publication, substack).unschedule_draft(draft_id)
    return f"Draft {draft_id} unscheduled successfully."


async def upload_image(
    image_base64: str,
    token: str | None = None,
    content_type: str = "image/png",
) -> dict[str, Any]:
    image = data_uri(content_type, base64.b64decode(image_base64))
    async with _authenticated_clients(token) as (publication, _substack):
        result = await ImagesService(publication).upload(image)
    return result.model_dump()

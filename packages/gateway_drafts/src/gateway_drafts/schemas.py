from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from gateway_drafts.converters.markdown import draft_body_to_markdown
from gateway_drafts.models.substack import (
    SubstackAiDetection,
    SubstackDraft,
    SubstackDraftCreated,
    SubstackDraftSummary,
    SubstackPrepublish,
    SubstackScheduledRelease,
)


class DraftSummaryResponse(BaseModel):
    id: int
    uuid: str
    title: str | None = None
    updated: str | None = None

    @classmethod
    def from_substack(cls, draft: SubstackDraftSummary) -> DraftSummaryResponse:
        return cls(
            id=draft.id,
            uuid=draft.uuid,
            title=draft.draft_title,
            updated=draft.draft_updated_at,
        )


class DraftsListResponse(BaseModel):
    items: list[DraftSummaryResponse]
    next: str | None = None

    @classmethod
    def from_substack(
        cls,
        drafts: list[SubstackDraftSummary],
        next_cursor: str | None = None,
    ) -> DraftsListResponse:
        return cls(
            items=[DraftSummaryResponse.from_substack(d) for d in drafts],
            next=next_cursor,
        )


DraftAudience = Literal["everyone", "only_free", "only_paid", "founding"]


_SETTINGS_DOCS = {
    "cover_image": "Cover image URL, e.g. the `url` returned by upload_image.",
    "seo_title": "SEO title (search results). Substack recommends under 60 characters.",
    "seo_description": "SEO description (search results). Substack recommends 50-160 characters.",
    "slug": "Post URL slug, the part after /p/.",
    "social_title": "Social preview title (link cards).",
    "social_description": "Social preview description (link cards).",
}


class PostSettings(BaseModel):
    """Optional post settings shared by create and update."""

    cover_image: str | None = Field(
        default=None, description=_SETTINGS_DOCS["cover_image"]
    )
    seo_title: str | None = Field(default=None, description=_SETTINGS_DOCS["seo_title"])
    seo_description: str | None = Field(
        default=None, description=_SETTINGS_DOCS["seo_description"]
    )
    slug: str | None = Field(default=None, description=_SETTINGS_DOCS["slug"])
    social_title: str | None = Field(
        default=None, description=_SETTINGS_DOCS["social_title"]
    )
    social_description: str | None = Field(
        default=None, description=_SETTINGS_DOCS["social_description"]
    )

    def provided_settings(self) -> dict[str, str | None]:
        return {
            name: getattr(self, name)
            for name in self.model_fields_set
            if name in _SETTINGS_DOCS
        }


class CreateDraftRequest(PostSettings):
    title: str | None = None
    subtitle: str | None = None
    body: str | None = None
    audience: DraftAudience = "everyone"
    tags: list[str] | None = Field(
        default=None,
        description="Tag names to put on the draft; missing ones are created.",
    )


class UpdateDraftRequest(PostSettings):
    title: str | None = None
    subtitle: str | None = None
    body: str | None = None
    add_tags: list[str] | None = Field(
        default=None, description="Tag names to add; missing ones are created."
    )
    remove_tags: list[str] | None = Field(
        default=None, description="Tag names to remove."
    )
    expected_updated_at: str | None = Field(
        default=None,
        description=(
            "The `updated_at` value returned when the draft was last read. When "
            "set, the update is rejected with 409 if the draft has changed since."
        ),
    )

    def provided_updates(self) -> dict[str, str | None]:
        """The text fields and post settings the caller actually set."""
        updates = {
            name: getattr(self, name)
            for name in self.model_fields_set
            if name in ("title", "subtitle", "body")
        }
        updates.update(self.provided_settings())
        return updates


class CreateDraftResponse(BaseModel):
    id: int
    uuid: str

    @classmethod
    def from_substack(cls, draft: SubstackDraftCreated) -> CreateDraftResponse:
        return cls(id=draft.id, uuid=draft.uuid)


class ScheduledReleaseState(BaseModel):
    trigger_at: str
    post_audience: str | None = None
    email_audience: str | None = None


class DraftResponse(BaseModel):
    title: str | None = None
    subtitle: str | None = None
    body: str | None = None
    updated_at: str | None = None
    audience: str | None = None
    is_published: bool | None = None
    post_date: str | None = None
    scheduled_releases: list[ScheduledReleaseState] = Field(default_factory=list)
    cover_image: str | None = None
    seo_title: str | None = None
    seo_description: str | None = None
    slug: str | None = None
    social_title: str | None = None
    social_description: str | None = None
    tags: list[str] | None = Field(
        default=None, description="Tag names; null when they were not read."
    )

    @classmethod
    def from_substack(
        cls, draft: SubstackDraft, tags: list[str] | None = None
    ) -> DraftResponse:
        return cls(
            cover_image=draft.cover_image,
            seo_title=draft.search_engine_title,
            seo_description=draft.search_engine_description,
            slug=draft.slug,
            social_title=draft.social_title,
            social_description=draft.description,
            tags=tags,
            title=draft.draft_title,
            subtitle=draft.draft_subtitle,
            body=draft_body_to_markdown(draft.draft_body) if draft.draft_body else None,
            updated_at=draft.draft_updated_at,
            audience=draft.audience,
            is_published=draft.is_published,
            post_date=draft.post_date,
            scheduled_releases=[
                ScheduledReleaseState(**s.model_dump()) for s in draft.postSchedules
            ],
        )


class ScheduleDraftRequest(BaseModel):
    scheduled_at: datetime
    post_audience: str | None = None
    email_audience: str | None = None


class ScheduleDraftResponse(BaseModel):
    scheduled_at: str
    post_audience: str
    email_audience: str

    @classmethod
    def from_substack(cls, release: SubstackScheduledRelease) -> ScheduleDraftResponse:
        return cls(
            scheduled_at=release.trigger_at,
            post_audience=release.post_audience,
            email_audience=release.email_audience,
        )


class PrepublishResponse(BaseModel):
    errors: list = Field(default_factory=list)
    suggestions: list = Field(default_factory=list)

    @classmethod
    def from_substack(cls, data: SubstackPrepublish) -> PrepublishResponse:
        return cls(errors=data.errors, suggestions=data.suggestions)


class AiDetectionResponse(BaseModel):
    type: str | None = None
    header: str | None = None
    details: str | None = None
    fraction_ai: float | None = None
    fraction_ai_assisted: float | None = None
    fraction_human: float | None = None
    can_disable: bool | None = None
    can_modify_disclosure: bool | None = None

    @classmethod
    def from_substack(cls, d: SubstackAiDetection) -> AiDetectionResponse:
        return cls(
            type=d.type,
            header=d.header,
            details=d.details,
            fraction_ai=d.fraction_ai,
            fraction_ai_assisted=d.fraction_ai_assisted,
            fraction_human=d.fraction_human,
            can_disable=d.can_disable,
            can_modify_disclosure=d.can_modify_disclosure,
        )


class ImageUploadResult(BaseModel):
    id: int
    url: str
    width: int
    height: int
    bytes: int
    content_type: str

    @classmethod
    def from_substack(cls, data: dict) -> ImageUploadResult:
        return cls(
            id=data["id"],
            url=data["url"],
            width=data["imageWidth"],
            height=data["imageHeight"],
            bytes=data["bytes"],
            content_type=data["contentType"],
        )

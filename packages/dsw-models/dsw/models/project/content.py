"""Project content (replies, labels, phase) compiled from project events.

Port of ``Wizard.Service.Project.Compiler.ProjectCompilerService``.
"""
from __future__ import annotations

import typing
from uuid import UUID

import pydantic

from ..common import BaseModel
from .common import PATH_SEPARATOR
from .events import (
    ClearReplyEvent,
    DeleteItemEvent,
    SetLabelsEvent,
    SetPhaseEvent,
    SetReplyEvent,
)
from .replies import ItemListReplyValue, Reply


if typing.TYPE_CHECKING:
    from collections.abc import Iterable

    from .events import ProjectEvent


class ProjectContent(BaseModel):
    phase_uuid: UUID | None = None
    replies: dict[str, Reply] = pydantic.Field(default_factory=dict)
    labels: dict[str, list[UUID]] = pydantic.Field(default_factory=dict)


def compile_project_events(
    events: Iterable[ProjectEvent],
    *,
    until: UUID | None = None,
) -> ProjectContent:
    """Apply events in order; stop after the event ``until`` (inclusive), e.g. a version's event."""
    content = ProjectContent()
    for event in events:
        if isinstance(event, SetReplyEvent):
            content.replies[event.path] = Reply(
                value=event.value, created_by=event.created_by, created_at=event.created_at,
                provenance=event.provenance)
        elif isinstance(event, ClearReplyEvent):
            content.replies.pop(event.path, None)
        elif isinstance(event, SetPhaseEvent):
            content.phase_uuid = event.phase_uuid
        elif isinstance(event, SetLabelsEvent):
            if event.value:
                content.labels[event.path] = list(event.value)
            else:
                content.labels.pop(event.path, None)
        elif isinstance(event, DeleteItemEvent):
            _delete_item(content, event)
        if until is not None and event.uuid == until:
            break
    return content


def _delete_item(content: ProjectContent, event: DeleteItemEvent) -> None:
    prefix = PATH_SEPARATOR.join((event.path, str(event.item_uuid), ''))
    for entries in (content.replies, content.labels):
        for path in [path for path in entries if path.startswith(prefix)]:
            del entries[path]
    reply = content.replies.get(event.path)
    if reply is None:
        return
    value = reply.value
    if isinstance(value, ItemListReplyValue):
        value = ItemListReplyValue(value=[uuid for uuid in value.value if uuid != event.item_uuid])
    content.replies[event.path] = Reply(
        value=value, created_by=event.created_by, created_at=event.created_at,
        provenance=event.provenance)

from typing import Annotated

from pydantic import Field

from app.sdk import ToolContext, tool

from .schemas import NoteFields


@tool()
async def echo_topic(
    ctx: ToolContext, topic: Annotated[str, Field(description="Topic to echo")], times: int = 1
) -> NoteFields:
    """Echo a topic back.

    Extra detail that is not part of the summary.
    """
    return NoteFields(topic=f"{ctx.pack.name}:{topic * times}", priority=times)


@tool(name="flag_note", write=True)
async def flag(ctx: ToolContext, note_id: str) -> str:
    """Flag a note for review."""
    return note_id

from pydantic import BaseModel


class NoteFields(BaseModel):
    topic: str
    priority: int

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        to_lower=True,
        max_length=320,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
    ),
]
AssignableRole = Literal["admin", "editor", "viewer"]  # super_admin can never be assigned via API


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    name: str | None
    avatar_url: str | None
    role: str
    is_active: bool
    last_login_at: datetime | None
    created_at: datetime


class MeOut(BaseModel):
    user: UserOut
    csrf_token: str


class InviteUserIn(BaseModel):
    email: Email
    role: AssignableRole = "viewer"


class UpdateUserIn(BaseModel):
    role: AssignableRole | None = None
    is_active: bool | None = None

    @model_validator(mode="after")
    def _not_empty(self) -> UpdateUserIn:
        if self.role is None and self.is_active is None:
            raise ValueError("Provide at least one of: role, is_active")
        return self


class UserList(BaseModel):
    items: list[UserOut]
    total: int = Field(ge=0)

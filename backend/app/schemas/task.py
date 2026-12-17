
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class TaskStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

class TaskCreate(BaseModel):
    project_id: int = Field(gt=0, strict=True)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=5000)


class TaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    title: str
    description: str
    status: TaskStatus


class TaskStatusUpdate(BaseModel):
    status: TaskStatus

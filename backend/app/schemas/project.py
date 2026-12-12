from pydantic import BaseModel, Field


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    repo_url: str = Field(min_length=1, max_length=2048)
    language: str = Field(default="Python", min_length=1, max_length=50)

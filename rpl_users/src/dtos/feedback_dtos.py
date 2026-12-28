from enum import Enum
from typing import Annotated

from pydantic import BaseModel, StringConstraints


class FeedbackCategory(str, Enum):
    PROBLEM = "problem"
    QUESTION = "question"
    SUGGESTION = "suggestion"


class FeedbackCreationDTO(BaseModel):
    category: FeedbackCategory
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]
    page: Annotated[str, StringConstraints(max_length=255)] = ""


class FeedbackResponseDTO(BaseModel):
    id: int

from typing import Annotated

from fastapi import APIRouter, Header, status

from rpl_users.src.deps.auth import CurrentUserDependency
from rpl_users.src.deps.database import DBSessionDependency
from rpl_users.src.dtos.feedback_dtos import FeedbackCreationDTO, FeedbackResponseDTO
from rpl_users.src.services.feedback import FeedbackService

router = APIRouter(prefix="/api/v3", tags=["Feedback"])


@router.post("/feedback", response_model=FeedbackResponseDTO, status_code=status.HTTP_201_CREATED)
def send_feedback(
    data: FeedbackCreationDTO,
    current_user: CurrentUserDependency,
    db: DBSessionDependency,
    user_agent: Annotated[str, Header()] = "",
):
    return FeedbackService(db).create(data, current_user, user_agent)

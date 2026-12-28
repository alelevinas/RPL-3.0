from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from rpl_users.src.dtos.feedback_dtos import FeedbackCreationDTO, FeedbackResponseDTO
from rpl_users.src.repositories.feedback import FeedbackRepository
from rpl_users.src.repositories.models.feedback import Feedback
from rpl_users.src.repositories.models.user import User

MAX_PER_USER_PER_HOUR = 10


class FeedbackService:
    def __init__(self, db: Session):
        self.feedback_repo = FeedbackRepository(db)

    def create(self, data: FeedbackCreationDTO, user: User, user_agent: str) -> FeedbackResponseDTO:
        an_hour_ago = datetime.now() - timedelta(hours=1)
        if self.feedback_repo.count_from_user_since(user.id, an_hour_ago) >= MAX_PER_USER_PER_HOUR:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many messages, try again later"
            )
        feedback = self.feedback_repo.save(
            Feedback(
                user_id=user.id,
                category=data.category.value,
                message=data.message,
                page=data.page,
                user_agent=user_agent[:255],
            )
        )
        return FeedbackResponseDTO(id=feedback.id)

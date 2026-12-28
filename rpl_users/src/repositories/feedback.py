from datetime import datetime

import sqlalchemy as sa

from .base import BaseRepository
from .models.feedback import Feedback


class FeedbackRepository(BaseRepository):

    def save(self, feedback: Feedback) -> Feedback:
        self.db_session.add(feedback)
        self.db_session.commit()
        self.db_session.refresh(feedback)
        return feedback

    def count_from_user_since(self, user_id: int, since: datetime) -> int:
        return self.db_session.execute(
            sa.select(sa.func.count())
            .select_from(Feedback)
            .where(Feedback.user_id == user_id, Feedback.date_created >= since)
        ).scalar_one()

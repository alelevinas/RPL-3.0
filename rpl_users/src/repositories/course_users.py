from datetime import datetime, timezone
from typing import Optional
from .base import BaseRepository

from .models.course_user import CourseUser
from .models.user import User

import sqlalchemy as sa


class CourseUsersRepository(BaseRepository):

    # Some databases don't have the `uq_course_user` constraint, so a user can have more than one row in the
    # same course (left by simultaneous enrolments). Everything here treats those rows as one enrolment.

    # ====================== PRIVATE - QUERYING ====================== #

    def __get_all_rows(self, course_id: int, user_id: int) -> list[CourseUser]:
        """All the rows of a user in a course, the one that counts first: accepted, then oldest."""
        return (
            self.db_session.execute(
                sa.select(CourseUser)
                .where(CourseUser.course_id == course_id, CourseUser.user_id == user_id)
                .order_by(CourseUser.accepted.desc(), CourseUser.id)
            )
            .scalars()
            .all()
        )

    # ====================== MANAGING ====================== #

    def save_new_course_user(
        self, course_id: int, user_id: int, role_id: int, accepted: bool = False
    ) -> CourseUser:
        # Simultaneous requests of the same user (a double click) wait here for each other. The commit is
        # needed: in MySQL, a transaction that has already read something would not see the row that the
        # other request saved while this one waited.
        self.db_session.commit()
        self.db_session.execute(sa.select(User.id).where(User.id == user_id).with_for_update())

        existing_course_user = self.get_course_user(course_id=course_id, user_id=user_id)
        if existing_course_user:
            self.db_session.commit()  # Releases the lock
            return existing_course_user

        new_course_user = CourseUser(course_id=course_id, user_id=user_id, role_id=role_id, accepted=accepted)
        self.db_session.add(new_course_user)
        self.db_session.commit()
        self.db_session.refresh(new_course_user)
        return new_course_user

    def update_course_user(
        self, course_id: int, user_id: int, role_id: Optional[int], accepted: Optional[bool]
    ) -> CourseUser:
        course_users = self.__get_all_rows(course_id, user_id)
        for course_user in course_users:
            if role_id:
                course_user.role_id = role_id
            if accepted:
                course_user.accepted = accepted
            course_user.last_updated = datetime.now(timezone.utc)
        self.db_session.commit()
        self.db_session.refresh(course_users[0])
        return course_users[0]

    def delete_course_user(self, course_id: int, user_id: int):
        for course_user in self.__get_all_rows(course_id, user_id):
            self.db_session.delete(course_user)
        self.db_session.commit()

    # ====================== QUERYING ====================== #

    def get_course_user(self, course_id: int, user_id: int) -> Optional[CourseUser]:
        return next(iter(self.__get_all_rows(course_id, user_id)), None)

    def get_course_users(self, course_id: int) -> list[CourseUser]:
        course_users = (
            self.db_session.execute(
                sa.select(CourseUser).where(CourseUser.course_id == course_id).order_by(CourseUser.id)
            )
            .scalars()
            .all()
        )
        course_user_per_user: dict[int, CourseUser] = {}
        for course_user in course_users:
            current = course_user_per_user.get(course_user.user_id)
            if current is None or (course_user.accepted and not current.accepted):
                course_user_per_user[course_user.user_id] = course_user
        return list(course_user_per_user.values())

from typing import List, Optional

import sqlalchemy as sa

from rpl_activities.src.repositories.base import BaseRepository

from .models.activity import Activity
from .models.activity_submission import ActivitySubmission
from .models.rpl_file import RPLFile
from .models.unit_test_suite import UnitTestSuite


class RPLFilesRepository(BaseRepository):
    def get_by_id(self, file_id: int) -> Optional[RPLFile]:
        return (
            self.db_session.execute(sa.select(RPLFile).where(RPLFile.id == file_id)).scalars().one_or_none()
        )

    def get_ids_in_course(self, file_ids: List[int], course_id: int) -> set[int]:
        """Which of these files belong to an activity of the course: its starting files, its unit
        tests or a submission to it."""
        starting = sa.select(Activity.starting_rplfile_id).where(
            Activity.course_id == course_id, Activity.starting_rplfile_id.in_(file_ids)
        )
        unit_tests = (
            sa.select(UnitTestSuite.test_rplfile_id)
            .join(Activity, Activity.id == UnitTestSuite.activity_id)
            .where(Activity.course_id == course_id, UnitTestSuite.test_rplfile_id.in_(file_ids))
        )
        submitted = (
            sa.select(ActivitySubmission.solution_rplfile_id)
            .join(Activity, Activity.id == ActivitySubmission.activity_id)
            .where(Activity.course_id == course_id, ActivitySubmission.solution_rplfile_id.in_(file_ids))
        )
        return {
            file_id
            for query in (starting, unit_tests, submitted)
            for file_id in self.db_session.execute(query).scalars()
        }

    def get_ids_visible_to_student(self, file_ids: List[int], course_id: int, user_id: int) -> set[int]:
        """Which of these files a student of the course may read: an active activity's starting files, their
        own submissions and, once they marked their own definitive solution, everyone else's while the
        activity is active."""
        starting = sa.select(Activity.starting_rplfile_id).where(
            Activity.course_id == course_id, Activity.active == True, Activity.starting_rplfile_id.in_(file_ids)
        )
        activities_with_own_final = sa.select(ActivitySubmission.activity_id).where(
            ActivitySubmission.user_id == user_id, ActivitySubmission.is_final_solution == True
        )
        submitted = (
            sa.select(ActivitySubmission.solution_rplfile_id)
            .join(Activity, Activity.id == ActivitySubmission.activity_id)
            .where(
                Activity.course_id == course_id,
                ActivitySubmission.solution_rplfile_id.in_(file_ids),
                sa.or_(
                    ActivitySubmission.user_id == user_id,
                    sa.and_(
                        Activity.active == True,
                        ActivitySubmission.is_final_solution == True,
                        ActivitySubmission.activity_id.in_(activities_with_own_final),
                    ),
                ),
            )
        )
        return {
            file_id for query in (starting, submitted) for file_id in self.db_session.execute(query).scalars()
        }

    def create_rplfile(self, file_name: str, file_type: str, data: bytes) -> RPLFile:
        rplfile = RPLFile(file_name=file_name, file_type=file_type, data=data)
        self.db_session.add(rplfile)
        self.db_session.flush()  # Saved together with what uses it: if that is refused, no file is left behind
        return rplfile

    def clone_rplfile(self, rplfile: RPLFile) -> RPLFile:
        new_rplfile = RPLFile(file_name=rplfile.file_name, file_type=rplfile.file_type, data=rplfile.data)
        self.db_session.add(new_rplfile)
        self.db_session.flush()
        return new_rplfile

    def update_rplfile(self, rplfile_id: int, file_name: str, file_type: str, data: bytes) -> RPLFile:
        rplfile = self.get_by_id(rplfile_id)
        rplfile.file_name = file_name
        rplfile.file_type = file_type
        rplfile.data = data
        self.db_session.commit()
        self.db_session.refresh(rplfile)
        return rplfile

    def delete_rplfiles(self, rplfiles_ids: List[int]) -> None:
        if not rplfiles_ids:
            return
        self.db_session.execute(sa.delete(RPLFile).where(RPLFile.id.in_(rplfiles_ids)))
        self.db_session.commit()

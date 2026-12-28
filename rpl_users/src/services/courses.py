import logging
from typing import List, Optional
from fastapi import HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials
import httpx
import uvicorn
from rpl_users.src.config import env
from rpl_users.src.deps.email import EmailHandler
from rpl_users.src.dtos.course_dtos import (
    CourseCreationRequestDTO,
    CourseUptateRequestDTO,
    CourseUserScoreResponseDTO,
    CourseUserUptateRequestDTO,
    CourseWithUserInformationResponseDTO,
    CourseUserResponseDTO,
)
from rpl_users.src.dtos.role_dtos import RoleResponseDTO
from rpl_users.src.dtos.university_dtos import UniversityResponseDTO
from rpl_users.src.dtos.course_dtos import CourseResponseDTO
from rpl_users.src.repositories.course_users import CourseUsersRepository
from rpl_users.src.repositories.models.user import User
from rpl_users.src.repositories.models.course import Course
from rpl_users.src.repositories.models.course_user import CourseUser
from rpl_users.src.repositories.models.role import Role
from rpl_users.src.repositories.roles import RolesRepository
from rpl_users.src.repositories.users import UsersRepository
from rpl_users.src.repositories.universities import UniversitiesRepository
from rpl_users.src.repositories.courses import CoursesRepository
from sqlalchemy.orm import Session


class CoursesService:
    def __init__(self, db_session: Session):
        self.activities_api_client = httpx.Client(
            base_url=f"{env.ACTIVITIES_API_URL}/api/v3", timeout=httpx.Timeout(120.0, connect=60.0)
        )

        self.users_repo = UsersRepository(db_session)
        self.roles_repo = RolesRepository(db_session)
        self.courses_repo = CoursesRepository(db_session)
        self.course_users_repo = CourseUsersRepository(db_session)
        self.universities_repo = UniversitiesRepository(db_session)

    # ====================== PRIVATE - PERMISSIONS ====================== #

    def __has_course_user_permissions(self, course_user: CourseUser, permissions: List[str]) -> bool:
        if course_user.user.is_admin:
            # super admin has all permissions
            return True
        else:
            return all(permission in course_user.role.get_permissions() for permission in permissions)

    # ====================== PRIVATE - ASSERTIONS ====================== #

    def __assert_or_else_raise_http_exception(
        self, assertion: bool, status_code: int, detail: str = ""
    ) -> Course:
        if assertion is False:
            raise HTTPException(status_code, detail)

    def __assert_course_exists(self, course_id: int) -> Course:
        course = self.courses_repo.get_course_with_id(course_id)
        self.__assert_or_else_raise_http_exception(
            course is not None, status.HTTP_400_BAD_REQUEST, "Course not found"
        )
        return course

    def __assert_user_exists(self, user_id: int) -> User:
        user = self.users_repo.get_user_with_id(user_id)
        self.__assert_or_else_raise_http_exception(
            user is not None, status.HTTP_400_BAD_REQUEST, "User not found"
        )
        return user

    def __assert_role_exists(self, role_name: str) -> Role:
        role = self._get_role_named(role_name)
        self.__assert_or_else_raise_http_exception(
            role is not None, status.HTTP_400_BAD_REQUEST, "Role not found"
        )
        return role

    def __assert_course_user_exists(self, course_id: int, user_id: int) -> CourseUser:
        """The user is in the course, even if a teacher has not accepted them yet."""
        course_user = self.course_users_repo.get_course_user(course_id, user_id)
        self.__assert_or_else_raise_http_exception(
            course_user is not None,
            status.HTTP_403_FORBIDDEN,
            "Couser user not found or does not have required permissions",
        )
        return course_user

    def __assert_course_user_exists_and_has_permissions(
        self, course_id: int, user_id: int, permissions: List[str] = []
    ) -> CourseUser:
        """The user can act in the course: a teacher accepted them (or they are an admin) and their
        role has the permissions."""
        course_user = self.course_users_repo.get_course_user(course_id, user_id)
        self.__assert_or_else_raise_http_exception(
            (course_user is not None)
            and (course_user.accepted or course_user.user.is_admin)
            and self.__has_course_user_permissions(course_user, permissions),
            status.HTTP_403_FORBIDDEN,
            "Couser user not found or does not have required permissions",
        )
        return course_user

    # ====================== PRIVATE - MANAGING - COURSES ====================== #

    def __create_course_as_admin(self, course_data: CourseCreationRequestDTO) -> Course:
        user_admin = self.users_repo.get_user_with_id(course_data.course_admin_user_id)
        if user_admin is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="User not found")

        new_course = self.courses_repo.save_new_course(course_data)
        self.course_users_repo.save_new_course_user(
            course_id=new_course.id,
            user_id=user_admin.id,
            role_id=self._get_role_named("course_admin").id,
            accepted=True,
        )

        return new_course

    def __delete_course(self, course: Course):
        course_users = self.course_users_repo.get_course_users(course.id)
        for course_user in course_users:
            self.course_users_repo.delete_course_user(course_id=course.id, user_id=course_user.user.id)

        self.courses_repo.delete_course(course.id)

    def __clone_course(
        self, course_data: CourseCreationRequestDTO, auth_header: HTTPAuthorizationCredentials
    ) -> Course:
        course = self.__assert_course_exists(course_data.id)

        course_data.img_uri = course_data.img_uri or course.img_uri
        course_data.description = course_data.description or course.description

        new_course = self.__create_course_as_admin(course_data)

        try:
            response = self.activities_api_client.post(
                url=f"/courses/{course.id}/activityCategories/clone",
                params={"to_course_id": new_course.id},
                headers={"Authorization": f"{auth_header.scheme} {auth_header.credentials}"},
            )
        except httpx.RequestError as e:
            self.__delete_course(new_course)
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Activities API is not available, try again later. Error details: {str(e)}",
            )
        if response.status_code != status.HTTP_201_CREATED:
            self.__delete_course(new_course)
            raise HTTPException(
                status_code=response.status_code,
                detail=f"Failed to clone course categories. Response from activities api was: {response.text}",
            )

        return new_course

    def __fetch_sorted_basic_score_summary_per_user(
        self, course_id: int, course_users: List[CourseUser], auth_header: HTTPAuthorizationCredentials
    ) -> list[dict[str, int]]:
        user_ids = [
            course_user.user_id for course_user in course_users if (course_user.role.name == "student")
        ]
        try:
            response = self.activities_api_client.get(
                url=f"/stats/courses/{course_id}/basicSummary",
                params={"user_ids": user_ids},
                headers={"Authorization": f"{auth_header.scheme} {auth_header.credentials}"},
            )
        except httpx.RequestError as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Activities API is not available, try again later",
            )
        if response.status_code != status.HTTP_200_OK:
            raise HTTPException(
                status_code=response.status_code,
                detail="Failed to fetch course scoreboard from activities API",
            )
        score_data_per_user = response.json()
        sorted_score_data_per_user = sorted(
            score_data_per_user, key=lambda user_data: user_data["total_score"], reverse=True
        )
        return sorted_score_data_per_user

    # ====================== MANAGING - COURSES ====================== #

    def create_course(
        self,
        course_data: CourseCreationRequestDTO,
        current_user: User,
        auth_header: HTTPAuthorizationCredentials,
    ) -> CourseResponseDTO:
        if not current_user.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Only admins can create courses"
            )

        if course_data.id is None:
            new_course = self.__create_course_as_admin(course_data)
        else:
            new_course = self.__clone_course(course_data, auth_header)

        return CourseResponseDTO.from_course(new_course)

    def update_course(
        self, course_id: int, new_course_data: CourseUptateRequestDTO, current_user: User
    ) -> CourseResponseDTO:
        self.__assert_course_exists(course_id)
        self.__assert_course_user_exists_and_has_permissions(course_id, current_user.id, ["course_edit"])

        updated_course = self.courses_repo.update_course(course_id, new_course_data)

        return CourseResponseDTO.from_course(updated_course)

    # ====================== QUERYING - COURSES ====================== #

    def hard_delete_course(
        self, course_id: int, current_user: User, auth_header: HTTPAuthorizationCredentials
    ) -> None:
        if not current_user.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Only admins can delete courses"
            )
        course = self.__assert_course_exists(course_id)
        if not course.deleted:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Course must be soft-deleted before hard deletion",
            )

        try:
            response = self.activities_api_client.delete(
                url=f"/courses/{course_id}/activityCategories",
                headers={"Authorization": f"{auth_header.scheme} {auth_header.credentials}"},
            )
        except httpx.RequestError as e:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail=f"Activities API is not available, try again later. Error details: {str(e)}",
            )
        if response.status_code != status.HTTP_204_NO_CONTENT:
            raise HTTPException(
                status_code=response.status_code,
                detail=f"Failed to delete course activity data. Response from activities api was: {response.text}",
            )

        self.__delete_course(course)

    def get_all_courses_including_their_relationship_with_user(
        self, current_user: User
    ) -> List[CourseWithUserInformationResponseDTO]:
        courses_with_user_info = []
        for course in self.courses_repo.get_all_courses():
            course_user = self.course_users_repo.get_course_user(course.id, current_user.id)
            if course_user:
                courses_with_user_info.append(
                    CourseWithUserInformationResponseDTO.from_course_and_user_info(
                        course, enrolled=True, accepted=course_user.accepted
                    )
                )
            else:
                courses_with_user_info.append(
                    CourseWithUserInformationResponseDTO.from_course_and_user_info(
                        course, enrolled=False, accepted=False
                    )
                )
        return courses_with_user_info

    def get_course_details(self, course_id: int, current_user: User) -> CourseResponseDTO:
        course = self.__assert_course_exists(course_id)
        self.__assert_course_user_exists_and_has_permissions(course_id, current_user.id, ["course_view"])

        return CourseResponseDTO.from_course(course)

    # ====================== MANAGING - COURSE USERS ====================== #

    def enroll_student_in_course(self, course_id: int, current_user: User) -> RoleResponseDTO:
        self.__assert_course_exists(course_id)

        course_user = self.course_users_repo.save_new_course_user(
            course_id=course_id,
            user_id=current_user.id,
            role_id=self._get_role_named("student").id,
            accepted=False,
        )

        return RoleResponseDTO.from_course_user(course_user)

    def update_course_user(
        self,
        course_id: int,
        user_id: int,
        new_course_user_data: CourseUserUptateRequestDTO,
        current_user: User,
        email_handler: EmailHandler,
    ) -> CourseUserResponseDTO:
        self.__assert_user_exists(user_id)
        self.__assert_course_exists(course_id)
        if new_course_user_data.role:
            role = self.__assert_role_exists(new_course_user_data.role)
        self.__assert_course_user_exists_and_has_permissions(course_id, current_user.id, ["user_manage"])
        course_user = self.__assert_course_user_exists(course_id, user_id)

        self.course_users_repo.update_course_user(
            course_id, user_id, role.id if new_course_user_data.role else None, new_course_user_data.accepted
        )

        if new_course_user_data.accepted:
            email_handler.send_course_acceptance_email(
                course_user.user.email, course_user.user, course_user.course
            )

        return CourseUserResponseDTO.from_course_user(course_user)

    def unenroll_course_user(self, course_id: int, current_user: User):
        self.__assert_course_exists(course_id)
        # Someone still waiting to be accepted can withdraw their request.
        self.__assert_course_user_exists(course_id, current_user.id)

        self.course_users_repo.delete_course_user(course_id=course_id, user_id=current_user.id)

    def delete_course_user(self, course_id: int, user_id: int, current_user: User):
        self.__assert_user_exists(user_id)
        self.__assert_course_exists(course_id)
        self.__assert_course_user_exists_and_has_permissions(course_id, current_user.id, ["user_manage"])
        self.__assert_course_user_exists(course_id, user_id)

        self.course_users_repo.delete_course_user(course_id=course_id, user_id=user_id)

    # ====================== QUERYING - COURSE USERS ====================== #

    def get_course_scoreboard(
        self, course_id: int, current_user: User, auth_header: HTTPAuthorizationCredentials
    ) -> List[CourseUserScoreResponseDTO]:
        self.__assert_course_exists(course_id)
        self.__assert_course_user_exists_and_has_permissions(course_id, current_user.id, ["course_view"])
        course_users = self.course_users_repo.get_course_users(course_id)

        sorted_score_data_per_user = self.__fetch_sorted_basic_score_summary_per_user(
            course_id, course_users, auth_header
        )
        course_user_scores = []
        for user_data in sorted_score_data_per_user:
            user_id = user_data["user_id"]
            course_user = next(
                (course_user for course_user in course_users if course_user.user_id == user_id), None
            )
            if course_user:
                course_user_scores.append(
                    CourseUserScoreResponseDTO(
                        id=course_user.user.id,
                        student_id=course_user.user.student_id,
                        name=course_user.user.name,
                        surname=course_user.user.surname,
                        img_uri=course_user.user.img_uri if course_user.user.img_uri else "",
                        total_score=user_data["total_score"],
                        successful_activities_count=user_data["successful_activities_count"],
                    )
                )
        return course_user_scores

    def get_user_permissions(self, course_id: int, current_user: User) -> List[str]:
        self.__assert_course_exists(course_id)
        course_user = self.__assert_course_user_exists_and_has_permissions(course_id, current_user.id, [])

        return course_user.get_permissions()

    def get_all_course_users_from_course(
        self,
        course_id: int,
        current_user: User,
        role_name: Optional[str],
        student_id: Optional[str],
        return_profile_pictures: Optional[bool] = False,
    ) -> List[CourseUserResponseDTO]:
        self.__assert_course_exists(course_id)
        self.__assert_course_user_exists_and_has_permissions(course_id, current_user.id, ["user_view"])

        course_users = self.course_users_repo.get_course_users(course_id)

        if role_name is not None:
            course_users = [course_user for course_user in course_users if course_user.role.name == role_name]
        if student_id is not None:
            course_users = [
                course_user for course_user in course_users if course_user.user.student_id == student_id
            ]
        if return_profile_pictures:
            return [
                CourseUserResponseDTO.from_course_user(
                    course_user, course_user.user.img_uri if course_user.user.img_uri else None
                )
                for course_user in course_users
            ]

        return [CourseUserResponseDTO.from_course_user(course_user) for course_user in course_users]

    def get_all_courses_from_user(self, user_id: int, current_user: User) -> List[CourseResponseDTO]:
        self.__assert_user_exists(user_id)
        self.__assert_or_else_raise_http_exception(
            user_id == current_user.id, status.HTTP_403_FORBIDDEN, "User can only view its own courses"
        )

        return [
            CourseResponseDTO.from_course(course)
            for course in self.courses_repo.get_all_courses_from_user(user_id)
        ]

    # ====================== PRIVATE - QUERYING - ROLES ====================== #

    def _get_role_named(self, role_name: str) -> Role:
        return self.roles_repo.get_role_named(role_name)

    # ====================== QUERYING - ROLES ====================== #

    def get_all_roles(self) -> List[RoleResponseDTO]:
        return [RoleResponseDTO.from_role(role) for role in self.roles_repo.get_all_roles()]

    # ====================== QUERYING - UNIVERSITIES ====================== #

    def get_all_universities(self) -> List[UniversityResponseDTO]:
        return [
            UniversityResponseDTO.from_university(university)
            for university in self.universities_repo.get_all_universities()
        ]

    # ====================== QUERYING - EXTERNAL COURSE USER AUTH ====================== #

    def get_course_user_for_ext_service(self, course_id, current_user: User) -> CourseUserResponseDTO:
        course_user = self.__assert_course_user_exists_and_has_permissions(course_id, current_user.id)

        return CourseUserResponseDTO.from_course_user(course_user)

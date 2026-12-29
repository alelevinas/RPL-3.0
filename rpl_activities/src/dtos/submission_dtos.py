from datetime import datetime
from typing import List, Optional
from fastapi import File, UploadFile
from pydantic import BaseModel

from rpl_activities.src.repositories.models import aux_models


# ==============================================================================
# User-facing DTOs


class SubmissionCreationRequestDTO(BaseModel):
    description: Optional[List[str]] = None
    submission_files: List[UploadFile] = File(...)
    model_config = {"extra": "forbid"}


class AllFinalSubmissionsResponseDTO(BaseModel):
    submission_rplfile_ids: List[int]  # the current user's come first
    own_submission_rplfile_ids: List[int] = []  # old data may hold more than one


class IOTestRunResultDTO(BaseModel):
    id: int
    name: str
    test_in: str
    expected_output: str
    run_output: str


class UnitTestRunResultDTO(BaseModel):
    id: int
    name: str
    passed: bool
    error_messages: Optional[str] = None


class SubmissionResultResponseDTO(BaseModel):
    id: int
    activity_id: int
    submission_rplfile_name: str
    submission_rplfile_type: aux_models.RPLFileType
    submission_rplfile_id: int
    activity_starting_rplfile_name: str
    activity_starting_rplfile_type: aux_models.RPLFileType
    activity_starting_rplfile_id: int
    activity_language: aux_models.LanguageWithVersion
    is_io_tested: bool
    activity_unit_tests_content: str = ""
    activity_io_tests_input: List[str] = []
    submission_status: aux_models.SubmissionStatus
    is_final_solution: bool
    submission_date: datetime
    ai_hint: Optional[str] = None
    exit_message: Optional[str] = None
    stderr: str = ""
    stdout: str = ""
    io_tests_run_results: Optional[List[IOTestRunResultDTO]] = None
    unit_tests_run_results: Optional[List[UnitTestRunResultDTO]] = None


# ==============================================================================
# Runner-facing DTOs


class SubmissionResponseDTO(BaseModel):
    id: int
    submission_rplfile_name: str
    submission_rplfile_type: aux_models.RPLFileType
    submission_rplfile_id: int
    activity_starting_rplfile_name: str
    activity_starting_rplfile_type: aux_models.RPLFileType
    activity_starting_rplfile_id: int
    activity_language: aux_models.LanguageWithVersion
    is_io_tested: bool
    compilation_flags: str = ""
    activity_unit_tests_content: str = ""
    activity_io_tests_input: List[str] = []
    # Lets the runner skip a submission that was already graded (a redelivered or re-sent job).
    status: Optional[aux_models.SubmissionStatus] = None


class UpdateSubmissionStatusRequestDTO(BaseModel):
    status: aux_models.SubmissionStatus


from shared.dtos import (
    SingleUnitTestRunReportDTO,
    UnitTestSuiteRunsSummaryDTO,
    TestsExecutionLogDTO
)


# ==============================================================================
# Used by both


class SubmissionWithMetadataOnlyResponseDTO(BaseModel):
    id: int
    submission_rplfile_name: str
    submission_rplfile_type: aux_models.RPLFileType
    submission_rplfile_id: int
    activity_starting_rplfile_name: str
    activity_starting_rplfile_type: aux_models.RPLFileType
    activity_starting_rplfile_id: int
    activity_language: aux_models.LanguageWithVersion
    is_io_tested: bool
    ai_hint: Optional[str] = None


class RequeueStuckSubmissionsResponseDTO(BaseModel):
    requeued: List[int] = []
    given_up: List[int] = []
    skipped_reason: Optional[str] = None

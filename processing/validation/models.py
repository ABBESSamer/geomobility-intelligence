"""Validation report models for dataset integrity and schema checks."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from processing.common.exceptions import FileValidationError
from processing.common.metadata import ValidationStatus


class ValidationSeverity(str, Enum):
    """Severity level of an individual validation finding."""

    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class ValidationIssue(BaseModel):
    """Structured finding emitted during dataset validation."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=1)
    severity: ValidationSeverity
    message: str = Field(..., min_length=1)
    context: dict[str, Any] = Field(default_factory=dict)


class ValidationReport(BaseModel):
    """Aggregated validation outcome with structured findings and metrics."""

    model_config = ConfigDict(extra="forbid")

    target: str
    validator_name: str
    validated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    issues: list[ValidationIssue] = Field(default_factory=list)
    metrics: dict[str, Any] = Field(default_factory=dict)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == ValidationSeverity.ERROR]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [i for i in self.issues if i.severity == ValidationSeverity.WARNING]

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0

    @property
    def status(self) -> ValidationStatus:
        if self.errors:
            return ValidationStatus.FAILED
        if self.warnings:
            return ValidationStatus.PASSED_WITH_WARNINGS
        return ValidationStatus.PASSED

    def add_error(
        self, code: str, message: str, **context: Any
    ) -> ValidationIssue:
        issue = ValidationIssue(
            code=code,
            severity=ValidationSeverity.ERROR,
            message=message,
            context=context,
        )
        self.issues.append(issue)
        return issue

    def add_warning(
        self, code: str, message: str, **context: Any
    ) -> ValidationIssue:
        issue = ValidationIssue(
            code=code,
            severity=ValidationSeverity.WARNING,
            message=message,
            context=context,
        )
        self.issues.append(issue)
        return issue

    def add_info(
        self, code: str, message: str, **context: Any
    ) -> ValidationIssue:
        issue = ValidationIssue(
            code=code,
            severity=ValidationSeverity.INFO,
            message=message,
            context=context,
        )
        self.issues.append(issue)
        return issue

    def raise_for_errors(self) -> None:
        """Raise ``FileValidationError`` if any ERROR-level issues were recorded."""
        if self.errors:
            raise FileValidationError(
                Path(self.target),
                [issue.message for issue in self.errors],
            )

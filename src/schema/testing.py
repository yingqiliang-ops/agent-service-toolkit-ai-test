from typing import Literal

from pydantic import BaseModel, Field


class TestCase(BaseModel):
    """A structured test case generated from a requirement."""

    title: str = Field(description="Short, action-oriented test case title.")
    priority: Literal["P0", "P1", "P2", "P3"] = Field(
        description="Business or quality priority for the case."
    )
    category: Literal[
        "happy_path",
        "negative",
        "boundary",
        "permission",
        "data_consistency",
        "regression",
        "performance",
    ] = Field(description="Primary coverage category.")
    preconditions: list[str] = Field(description="Required state before execution.")
    steps: list[str] = Field(description="Executable test steps.")
    expected_result: str = Field(description="Observable and verifiable expected result.")
    assertions: list[str] = Field(description="Concrete checks to make the case testable.")


class TestCaseCollection(BaseModel):
    """Container for generated test cases."""

    cases: list[TestCase] = Field(description="Generated test cases.")


class ReviewFinding(BaseModel):
    """A gap or improvement found during test case review."""

    severity: Literal["high", "medium", "low"] = Field(description="Impact of the gap.")
    finding: str = Field(description="What is missing or unclear.")
    suggestion: str = Field(description="How to improve the generated cases.")


class TestReview(BaseModel):
    """Quality review of generated test cases."""

    score: int = Field(description="Overall score from 0 to 100.", ge=0, le=100)
    coverage_summary: str = Field(description="Short summary of coverage quality.")
    missing_points: list[ReviewFinding] = Field(description="Coverage gaps and improvements.")
    regression_focus: list[str] = Field(
        description="Scenarios that should be kept in the regression suite."
    )


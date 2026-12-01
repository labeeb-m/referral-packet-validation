"""Configurable prototype field requirements for SNF referral documentation."""

from collections.abc import Mapping
from enum import StrEnum
from typing import Self

from pydantic import Field, model_validator

from .documents import FrozenModel, NonBlank


class Requirement(StrEnum):
    REQUIRED = "required"
    OPTIONAL = "optional"
    CONDITIONALLY_REQUIRED = "conditionally_required"
    NOT_APPLICABLE = "not_applicable"


class FieldRequirement(FrozenModel):
    field_path: NonBlank
    requirement: Requirement
    required_when: NonBlank | None = None
    rationale: NonBlank

    @model_validator(mode="after")
    def validate_condition(self) -> Self:
        if (self.required_when is not None) != (
            self.requirement is Requirement.CONDITIONALLY_REQUIRED
        ):
            raise ValueError("a condition is required only for conditionally required fields")
        return self

    def resolve(self, context: Mapping[str, bool]) -> Requirement:
        if self.required_when is None or self.required_when not in context:
            return self.requirement
        return Requirement.REQUIRED if context[self.required_when] else Requirement.OPTIONAL


class CompletenessProfile(FrozenModel):
    profile_id: NonBlank
    revision: int = Field(ge=1)
    description: NonBlank
    rules: tuple[FieldRequirement, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_paths(self) -> Self:
        if len({rule.field_path for rule in self.rules}) != len(self.rules):
            raise ValueError("profile field paths must be unique")
        return self


SNF_PROFILE = CompletenessProfile(
    profile_id="prototype-snf",
    revision=1,
    description="Synthetic prototype profile. Requirements express project policy.",
    rules=(
        FieldRequirement(
            field_path="patient_identity.full_name",
            requirement=Requirement.REQUIRED,
            rationale="Identify the patient named by the referral.",
        ),
        FieldRequirement(
            field_path="hospitalization.encounter_id",
            requirement=Requirement.REQUIRED,
            rationale="Identify the episode covered by the referral.",
        ),
        FieldRequirement(
            field_path="medications[].prescribed_dose",
            requirement=Requirement.CONDITIONALLY_REQUIRED,
            required_when="relevant_medication_listed",
            rationale="Document dose for a listed medication when the rule applies.",
        ),
        FieldRequirement(
            field_path="hospitalization.discharge_date",
            requirement=Requirement.CONDITIONALLY_REQUIRED,
            required_when="discharge_date_finalized",
            rationale="A planned transfer may be pending a finalized date.",
        ),
        FieldRequirement(
            field_path="allergies",
            requirement=Requirement.REQUIRED,
            rationale="Document allergies or an explicit no-known-allergies statement.",
        ),
        FieldRequirement(
            field_path="clinical_summary",
            requirement=Requirement.OPTIONAL,
            rationale="Narrative summary text varies by packet.",
        ),
        FieldRequirement(
            field_path="patient_identity.blood_group",
            requirement=Requirement.NOT_APPLICABLE,
            rationale="Blood group falls outside this prototype profile.",
        ),
    ),
)

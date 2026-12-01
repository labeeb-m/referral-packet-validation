"""Canonical clinical facts before source reconciliation."""

from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import Annotated

from pydantic import Field

from .documents import DocumentTime, FrozenModel, NonBlank
from .evidence import Observation


NonNegativeInt = Annotated[int, Field(ge=0, strict=True)]
NonNegativeDecimal = Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]


class DiagnosisContext(StrEnum):
    ACTIVE = "active"
    HISTORICAL = "historical"
    SUSPECTED = "suspected"
    NEGATED = "negated"
    RESOLVED = "resolved"


class DiagnosisSubject(StrEnum):
    PATIENT = "patient"
    FAMILY_MEMBER = "family_member"


class MedicationStatus(StrEnum):
    ACTIVE = "active"
    HELD = "held"
    DISCONTINUED = "discontinued"
    UNKNOWN = "unknown"


class CodedIdentifier(FrozenModel):
    code: NonBlank
    system: NonBlank | None = None


class Quantity(FrozenModel):
    amount: NonNegativeDecimal
    unit: NonBlank


class AsNeeded(FrozenModel):
    prn: bool = Field(strict=True)
    indication: NonBlank | None = None


class PatientIdentity(FrozenModel):
    full_name: tuple[Observation[NonBlank], ...] = ()
    date_of_birth: tuple[Observation[date], ...] = ()
    medical_record_number: tuple[Observation[NonBlank], ...] = ()
    age_years: tuple[Observation[NonNegativeInt], ...] = ()
    age_reference_date: tuple[Observation[date], ...] = ()


class Hospitalization(FrozenModel):
    admission_date: tuple[Observation[date], ...] = ()
    encounter_id: tuple[Observation[NonBlank], ...] = ()
    discharge_date: tuple[Observation[date], ...] = ()
    discharge_or_transfer_status: tuple[Observation[NonBlank], ...] = ()


class Diagnosis(FrozenModel):
    diagnosis_id: NonBlank
    name: tuple[Observation[NonBlank], ...] = ()
    code: tuple[Observation[CodedIdentifier], ...] = ()
    clinical_status: tuple[Observation[NonBlank], ...] = ()
    context: tuple[Observation[DiagnosisContext], ...] = ()
    subject: tuple[Observation[DiagnosisSubject], ...] = ()


class Medication(FrozenModel):
    medication_id: NonBlank
    name: tuple[Observation[NonBlank], ...] = ()
    normalized_identifier: tuple[Observation[CodedIdentifier], ...] = ()
    formulation: tuple[Observation[NonBlank], ...] = ()
    strength: tuple[Observation[Quantity], ...] = ()
    prescribed_dose: tuple[Observation[NonNegativeDecimal], ...] = ()
    dose_unit: tuple[Observation[NonBlank], ...] = ()
    administered_dose: tuple[Observation[Quantity], ...] = ()
    route: tuple[Observation[NonBlank], ...] = ()
    frequency: tuple[Observation[NonBlank], ...] = ()
    status: tuple[Observation[MedicationStatus], ...] = ()
    effective_at: tuple[Observation[DocumentTime], ...] = ()
    as_needed: tuple[Observation[AsNeeded], ...] = ()


class Allergy(FrozenModel):
    allergy_id: NonBlank
    allergen: tuple[Observation[NonBlank], ...] = ()
    reaction: tuple[Observation[NonBlank], ...] = ()
    severity: tuple[Observation[NonBlank], ...] = ()
    status: tuple[Observation[NonBlank], ...] = ()


class AllergyInformation(FrozenModel):
    entries: tuple[Allergy, ...] = ()
    no_known_allergies: tuple[Observation[bool], ...] = ()


class FunctionalStatus(FrozenModel):
    mobility: tuple[Observation[NonBlank], ...] = ()
    assistive_devices: tuple[Observation[tuple[NonBlank, ...]], ...] = ()
    people_required_for_assistance: tuple[Observation[NonNegativeInt], ...] = ()
    activities_of_daily_living: tuple[Observation[NonBlank], ...] = ()
    qualifiers_and_limitations: tuple[Observation[NonBlank], ...] = ()


class CareRequirements(FrozenModel):
    nursing: tuple[Observation[NonBlank], ...] = ()
    therapy: tuple[Observation[NonBlank], ...] = ()
    medical_equipment: tuple[Observation[NonBlank], ...] = ()
    other: tuple[Observation[NonBlank], ...] = ()


class ClinicalClaim(FrozenModel):
    claim_id: NonBlank
    statement: tuple[Observation[NonBlank], ...] = ()


class ClinicalRecord(FrozenModel):
    patient_identity: PatientIdentity = Field(default_factory=PatientIdentity)
    hospitalization: Hospitalization = Field(default_factory=Hospitalization)
    diagnoses: tuple[Diagnosis, ...] = ()
    medications: tuple[Medication, ...] = ()
    allergies: AllergyInformation = Field(default_factory=AllergyInformation)
    functional_status: FunctionalStatus = Field(default_factory=FunctionalStatus)
    care_requirements: CareRequirements = Field(default_factory=CareRequirements)
    clinical_summary: tuple[ClinicalClaim, ...] = ()

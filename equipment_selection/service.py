"""Qt-free equipment selection service.

This is the single controller the application talks to. It performs the whole
Phase 3 workflow and keeps every engineering decision out of the widgets:

    Room Engineering Result
        -> EquipmentRequirement        (requirements.py)
        -> Catalog Registry / Repository (Phase 1 catalog + engine)
        -> Candidate Filtering         (Phase 1 engine, per registered catalog)
        -> Engineering Compatibility   (compatibility.py)
        -> Candidate Ranking           (compatibility.py)
        -> User Selection              (the UI picks one evaluation)
        -> Confirmed Equipment Assignment (persistence.py)

There is no second selection engine here. The Phase 1
:class:`~equipment_selection.engine.EquipmentSelectionEngine` still does the
catalog query; this service supplies the requirement, resolves the eligible
catalogs from the :class:`~catalog.registry.CatalogRegistry`, and then applies
the Phase 3 compatibility and ranking rules to the engine's results.

Nothing in this module imports Qt.
"""
from __future__ import annotations

import sqlite3
import uuid
from dataclasses import dataclass, field
from typing import Any, Mapping

from catalog.errors import CatalogRegistryError
from catalog.existing import bootstrap_registry
from catalog.registry import CatalogEntry, CatalogRegistry
from catalog.schema import CanonicalEquipment
from catalog.storage import read_records

from .compatibility import (
    CandidateEvaluation,
    CompatibilityStatus,
    evaluate_candidate,
    rank_candidates,
    required_esp_provenance_issue,
)
from .models import EquipmentSelectionResult
from .persistence import (
    ConfirmedSelection,
    SelectionRevalidation,
    SelectionStaleness,
    utc_now,
)
from .registry_repository import RegistryCatalogSource
from .requirements import (
    APPLICATION_UNKNOWN,
    EquipmentRequirement,
    RequirementStatus,
    SelectionPolicy,
)


@dataclass(frozen=True)
class SelectionOutcome:
    """Everything the UI needs to explain one selection request."""

    requirement: EquipmentRequirement
    acceptable: tuple[CandidateEvaluation, ...] = ()
    rejected: tuple[CandidateEvaluation, ...] = ()
    policy: SelectionPolicy = field(default_factory=SelectionPolicy)
    catalogs_considered: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def evaluated_count(self) -> int:
        return len(self.acceptable) + len(self.rejected)

    @property
    def has_candidates(self) -> bool:
        return bool(self.acceptable)

    def best(self) -> CandidateEvaluation | None:
        return self.acceptable[0] if self.acceptable else None

    def as_dict(self) -> dict[str, Any]:
        return {
            "requirement": self.requirement.as_dict(),
            "policy": self.policy.as_dict(),
            "catalogs_considered": list(self.catalogs_considered),
            "notes": list(self.notes),
            "evaluated_count": self.evaluated_count,
            "acceptable": [item.as_dict() for item in self.acceptable],
            "rejected": [item.as_dict() for item in self.rejected],
        }


class EquipmentSelectionService:
    """Application-facing controller for equipment selection."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        *,
        registry: CatalogRegistry | None = None,
        policy: SelectionPolicy | None = None,
    ) -> None:
        self.connection = connection
        self.policy = policy or SelectionPolicy()
        self._registry = registry
        self._source: RegistryCatalogSource | None = None
        self._record_cache: dict[str, list[CanonicalEquipment]] = {}

    # -- registry --------------------------------------------------------
    @property
    def registry(self) -> CatalogRegistry:
        """The live catalog registry, bootstrapped from the database if needed.

        The shipped database predates the registry, so we register the catalogs
        that are physically present rather than assuming a registry table.
        """
        if self._registry is None:
            self._registry = bootstrap_registry(self.connection)
        return self._registry

    @property
    def source(self) -> RegistryCatalogSource:
        if self._source is None:
            self._source = RegistryCatalogSource(self.registry)
        return self._source

    def eligible_catalogs(self, application: str) -> list[CatalogEntry]:
        """Enabled catalogs whose category serves this application."""
        categories = set(self.policy.categories_for(application))
        return [
            entry
            for entry in self.registry.list(enabled=True)
            if entry.category in categories
        ]

    def catalog_specs(self):
        """Registry-derived catalog list for the UI picker."""
        return self.source.catalog_specs()

    # -- catalog record access ------------------------------------------
    def _records_for(self, entry: CatalogEntry) -> list[CanonicalEquipment]:
        cached = self._record_cache.get(entry.catalog_id)
        if cached is None:
            cached = read_records(
                self.connection, entry.table_prefix, catalog_id=entry.catalog_id
            )
            self._record_cache[entry.catalog_id] = cached
        return cached

    @staticmethod
    def _record_identity(
        record: CanonicalEquipment, result: EquipmentSelectionResult
    ) -> str:
        """Stable record identity, without inventing a value.

        Newer catalogs carry an explicit ``equipment_id``. Legacy catalogs only
        have the database primary key, which the engine exposes as ``model_id``;
        we use that as the identity rather than fabricating a model string.
        """
        explicit = record.get("equipment_id")
        if explicit not in (None, ""):
            return str(explicit)
        return str(result.model_id)

    def _match_record(
        self, entry: CatalogEntry, result: EquipmentSelectionResult
    ) -> CanonicalEquipment | None:
        records = self._records_for(entry)
        # Prefer an explicit equipment_id match, then fall back to model number.
        for record in records:
            explicit = record.get("equipment_id")
            if explicit not in (None, "") and str(explicit) == str(result.model_id):
                return record
        for record in records:
            if record.get("model") == result.model_number:
                return record
        return None

    # -- request construction -------------------------------------------
    def _request_kwargs(
        self,
        requirement: EquipmentRequirement,
        *,
        fan_speed: str = "Any",
    ) -> dict[str, Any]:
        """Translate a typed requirement into Phase 1 engine inputs.

        Margins are *not* applied here: the Phase 3 evaluator applies the
        policy margins exactly once, so the engine must see the raw design
        values. Capacity and airflow stay separate inputs.
        """
        return {
            "required_capacity": requirement.required_total_capacity_btuh,
            "required_sensible_capacity": (
                requirement.required_sensible_capacity_btuh or 0.0
            ),
            "required_airflow": requirement.required_airflow_cfm or 0.0,
            "required_esp": requirement.required_esp_inwg or 0.0,
            "required_esp_source_reference": (
                (requirement.provenance.get("required_esp") or {}).get(
                    "source_reference"
                )
            ),
            "required_esp_source_kind": (
                (requirement.provenance.get("required_esp") or {}).get(
                    "source_kind"
                )
            ),
            "heating_load": requirement.required_heating_capacity_btuh or 0.0,
            "fan_speed": fan_speed or "Any",
            "phase_filter": requirement.phase or "Any",
            "indoor_db_c": requirement.design_indoor_db_c,
            "indoor_wb_c": requirement.design_indoor_wb_c,
            "outdoor_db_c": requirement.design_outdoor_db_c,
            "heating_outdoor_condition": requirement.provenance.get("heating_outdoor_condition"),
            "max_sound_dba": requirement.max_sound_dba or 0.0,
            "capacity_margin_percent": 0.0,
            "enforce_ceiling": False,
        }

    # -- candidate discovery --------------------------------------------
    def candidates_for(
            self, requirement: EquipmentRequirement,
            *, expected_system_id: str | None = None,
            fan_speed: str = "Any") -> SelectionOutcome:
        """Run the full selection pipeline for one requirement."""
        if expected_system_id is not None and (
                str(requirement.system_id or "").strip() != str(expected_system_id).strip()):
            raise ValueError(
                "equipment requirement system_id does not match expected_system_id")
        if requirement.status is not RequirementStatus.VALID:
            return SelectionOutcome(
                requirement=requirement,
                policy=self.policy,
                notes=(
                    f"requirement is {requirement.status}; no catalog search was run",
                ),
            )
        esp_issue = required_esp_provenance_issue(requirement)
        if esp_issue:
            return SelectionOutcome(
                requirement=requirement,
                policy=self.policy,
                notes=(esp_issue,),
            )
        missing_conditions = [
            name for name, value in (
                ("indoor dry-bulb temperature", requirement.design_indoor_db_c),
                ("indoor wet-bulb temperature", requirement.design_indoor_wb_c),
                ("outdoor dry-bulb temperature", requirement.design_outdoor_db_c),
            ) if value is None
        ]
        if missing_conditions:
            return SelectionOutcome(
                requirement=requirement,
                policy=self.policy,
                notes=("design conditions required for catalog performance lookup: "
                       + ", ".join(missing_conditions),),
            )

        if (
            (requirement.required_heating_capacity_btuh or 0) > 0
            and not str(requirement.provenance.get("heating_outdoor_condition") or "").strip()
        ):
            return SelectionOutcome(
                requirement=requirement,
                policy=self.policy,
                notes=("heating outdoor design condition is required when a heating load is specified",),
            )

        entries = self.eligible_catalogs(requirement.application)
        if not entries:
            return SelectionOutcome(
                requirement=requirement,
                policy=self.policy,
                notes=(
                    "no enabled catalog serves application "
                    f"{requirement.application!r}",
                ),
            )

        kwargs = self._request_kwargs(requirement, fan_speed=fan_speed)
        evaluations: list[CandidateEvaluation] = []
        considered: list[str] = []
        notes: list[str] = []

        for entry in entries:
            considered.append(entry.catalog_id)
            try:
                results = self.source.select(
                    self.connection, entry.catalog_id, **kwargs
                )
            except (sqlite3.Error, ValueError) as exc:  # pragma: no cover - defensive
                notes.append(f"catalog {entry.catalog_id} could not be queried: {exc}")
                continue
            for result in results:
                record = self._match_record(entry, result)
                evaluations.append(
                    evaluate_candidate(
                        requirement,
                        result,
                        policy=self.policy,
                        catalog_entry=entry,
                        catalog_record=record,
                    )
                )

        acceptable, rejected = rank_candidates(evaluations)
        if not evaluations:
            notes.append("the eligible catalogs returned no equipment models")
        return SelectionOutcome(
            requirement=requirement,
            acceptable=tuple(acceptable),
            rejected=tuple(rejected),
            policy=self.policy,
            catalogs_considered=tuple(considered),
            notes=tuple(notes),
        )

    # -- confirmation ----------------------------------------------------
    def confirm(
        self,
        requirement: EquipmentRequirement,
        evaluation: CandidateEvaluation,
        *,
        confirmed_by: str = "user",
        configuration: Mapping[str, Any] | None = None,
        selection_id: str | None = None,
        expected_system_id: str | None = None,
    ) -> ConfirmedSelection:
        """Persist a user's explicit choice of one evaluated candidate."""
        if expected_system_id is not None and (
                str(requirement.system_id or "").strip() != str(expected_system_id).strip()):
            raise ValueError(
                "equipment requirement system_id does not match expected_system_id")
        esp_issue = required_esp_provenance_issue(requirement)
        if esp_issue:
            raise ValueError(esp_issue)
        if not evaluation.is_acceptable:
            raise ValueError(
                "cannot confirm a candidate whose status is "
                f"{evaluation.status!r}; choose a compatible unit"
            )
        if (
            evaluation.required_total_capacity_btuh
            != requirement.required_total_capacity_btuh
        ):
            raise ValueError(
                "candidate was evaluated against a different requirement"
            )

        record = dict(evaluation.catalog_record or {})
        design_conditions = {
            "indoor_db_c": requirement.design_indoor_db_c,
            "indoor_wb_c": requirement.design_indoor_wb_c,
            "outdoor_db_c": requirement.design_outdoor_db_c,
            "heating_outdoor_condition": requirement.provenance.get("heating_outdoor_condition"),
            "required_esp_inwg": requirement.required_esp_inwg,
            "max_sound_dba": requirement.max_sound_dba,
            "application": requirement.application,
        }
        available_esp_provenance = {
            "status": (
                "VERIFIED_CATALOG_OPERATING_POINT"
                if evaluation.available_esp_inwg is not None
                and evaluation.catalog_airflow_cfm is not None
                else "UNAVAILABLE"
            ),
            "source": "selected catalog airflow operating point",
            "value_inwg": evaluation.available_esp_inwg,
            "airflow_cfm": evaluation.catalog_airflow_cfm,
            "catalog_id": evaluation.catalog_id,
            "catalog_version": evaluation.catalog_version,
            "catalog_sha256": str(
                evaluation.provenance.get("catalog_sha256", "")
            ),
        }
        required_esp_source = dict(
            requirement.provenance.get("required_esp") or {}
        )
        required_esp_provenance = {
            "status": required_esp_source.get("status", "SOURCE_NOT_CAPTURED"),
            "source": requirement.source,
            "value_inwg": requirement.required_esp_inwg,
            "source_reference": required_esp_source.get("source_reference"),
            "requirement_provenance": required_esp_source,
        }
        return ConfirmedSelection(
            selection_id=selection_id or uuid.uuid4().hex,
            room_id=requirement.room_id,
            room_name=requirement.room_name,
            system_id=requirement.system_id,
            quantity=max(1, int(requirement.quantity or 1)),
            catalog_id=evaluation.catalog_id,
            catalog_version=evaluation.catalog_version,
            catalog_name=evaluation.catalog_name,
            catalog_sha256=str(evaluation.provenance.get("catalog_sha256", "")),
            manufacturer=evaluation.manufacturer,
            model=evaluation.model,
            equipment_id=evaluation.equipment_id,
            category=evaluation.category,
            required_total_capacity_btuh=requirement.required_total_capacity_btuh,
            required_sensible_capacity_btuh=(
                requirement.required_sensible_capacity_btuh
            ),
            required_heating_capacity_btuh=(
                requirement.required_heating_capacity_btuh
            ),
            required_airflow_cfm=requirement.required_airflow_cfm,
            catalog_total_capacity_btuh=evaluation.catalog_total_capacity_btuh,
            catalog_sensible_capacity_btuh=evaluation.catalog_sensible_capacity_btuh,
            catalog_airflow_cfm=evaluation.catalog_airflow_cfm,
            catalog_max_esp_inwg=evaluation.catalog_max_esp_inwg,
            available_esp_inwg=evaluation.available_esp_inwg,
            status=str(evaluation.status),
            warnings=tuple(evaluation.warnings),
            ranking_explanation=evaluation.ranking_explanation,
            policy_version=evaluation.policy_version or self.policy.version,
            confirmed_at_utc=utc_now(),
            confirmed_by=confirmed_by,
            design_conditions=design_conditions,
            configuration=dict(configuration or {}),
            provenance=dict(evaluation.provenance),
            available_esp_provenance=available_esp_provenance,
            required_esp_provenance=required_esp_provenance,
            requirement_snapshot=requirement.as_dict(),
            catalog_record=record,
        )

    # -- revalidation ----------------------------------------------------
    @staticmethod
    def _requirement_from_snapshot(
        snapshot: Mapping[str, Any],
    ) -> EquipmentRequirement:
        return EquipmentRequirement(
            room_id=str(snapshot.get("room_id", "")),
            room_name=str(snapshot.get("room_name", "")),
            system_id=str(snapshot.get("system_id", "")),
            application=str(snapshot.get("application", APPLICATION_UNKNOWN)),
            required_total_capacity_btuh=float(
                snapshot.get("required_total_capacity_btuh") or 0.0
            ),
            required_sensible_capacity_btuh=snapshot.get(
                "required_sensible_capacity_btuh"
            ),
            required_heating_capacity_btuh=snapshot.get(
                "required_heating_capacity_btuh"
            ),
            required_airflow_cfm=snapshot.get("required_airflow_cfm"),
            design_indoor_db_c=snapshot.get("design_indoor_db_c"),
            design_indoor_wb_c=snapshot.get("design_indoor_wb_c"),
            design_outdoor_db_c=snapshot.get("design_outdoor_db_c"),
            required_esp_inwg=snapshot.get("required_esp_inwg"),
            max_sound_dba=snapshot.get("max_sound_dba"),
            phase=str(snapshot.get("phase", "Any")),
            voltage_v=snapshot.get("voltage_v"),
            equipment_type=snapshot.get("equipment_type"),
            quantity=int(snapshot.get("quantity") or 1),
            source=str(snapshot.get("source", "room_engineering")),
            provenance=dict(snapshot.get("provenance") or {}),
        )

    def revalidate(
        self,
        selection: ConfirmedSelection,
        requirement: EquipmentRequirement | None = None,
    ) -> SelectionRevalidation:
        """Check a saved selection against current catalogs and requirements.

        A confirmed selection is never silently replaced. This reports what
        changed so the UI can mark it for revalidation instead.
        """
        reasons: list[str] = []
        status = SelectionStaleness.CURRENT

        try:
            entry = self.registry.get(selection.catalog_id)
        except (KeyError, CatalogRegistryError):
            return SelectionRevalidation(
                selection_id=selection.selection_id,
                status=SelectionStaleness.CATALOG_MISSING,
                reasons=(
                    f"catalog {selection.catalog_id!r} is no longer registered",
                ),
            )

        if entry.version != selection.catalog_version:
            status = SelectionStaleness.CATALOG_VERSION_CHANGED
            reasons.append(
                f"catalog version changed {selection.catalog_version} -> {entry.version}"
            )

        records = self._records_for(entry)
        record = None
        for candidate in records:
            explicit = candidate.get("equipment_id")
            if explicit not in (None, "") and str(explicit) == str(
                selection.equipment_id
            ):
                record = candidate
                break
        if record is None:
            for candidate in records:
                if candidate.get("model") == selection.model:
                    record = candidate
                    break
        if record is None:
            return SelectionRevalidation(
                selection_id=selection.selection_id,
                status=SelectionStaleness.RECORD_MISSING,
                reasons=(
                    f"model {selection.model!r} is no longer in catalog "
                    f"{selection.catalog_id!r}",
                ),
            )

        current_requirement = requirement or self._requirement_from_snapshot(
            selection.requirement_snapshot
        )
        if self._requirement_changed(selection, current_requirement):
            status = SelectionStaleness.REQUIREMENT_CHANGED
            reasons.append("the room/system requirement changed since confirmation")

        outcome = self.candidates_for(current_requirement)
        match = None
        for evaluation in outcome.acceptable:
            if (
                evaluation.catalog_id == selection.catalog_id
                and evaluation.model == selection.model
            ):
                match = evaluation
                break
        if match is None:
            for evaluation in outcome.rejected:
                if (
                    evaluation.catalog_id == selection.catalog_id
                    and evaluation.model == selection.model
                ):
                    match = evaluation
                    break

        if match is None:
            return SelectionRevalidation(
                selection_id=selection.selection_id,
                status=SelectionStaleness.NO_LONGER_COMPATIBLE,
                reasons=tuple(
                    reasons
                    + ["the selected model no longer appears in the catalog results"]
                ),
                current_status=None,
            )
        if not match.is_acceptable:
            return SelectionRevalidation(
                selection_id=selection.selection_id,
                status=SelectionStaleness.NO_LONGER_COMPATIBLE,
                reasons=tuple(
                    reasons
                    + [
                        f"current status {match.status}: "
                        + "; ".join(match.rejection_reasons)
                    ]
                ),
                current_status=str(match.status),
                current_candidate=match.as_dict(),
            )

        if (
            status is SelectionStaleness.CURRENT
            and match.status is CompatibilityStatus.COMPATIBLE_WITH_WARNINGS
            and selection.status != str(match.status)
        ):
            status = SelectionStaleness.NEEDS_REVALIDATION
            reasons.append("the selection now carries new warnings")

        return SelectionRevalidation(
            selection_id=selection.selection_id,
            status=status,
            reasons=tuple(reasons),
            current_status=str(match.status),
            current_candidate=match.as_dict(),
        )

    @staticmethod
    def _requirement_changed(
        selection: ConfirmedSelection, requirement: EquipmentRequirement
    ) -> bool:
        def differs(a: float | None, b: float | None) -> bool:
            if a is None or b is None:
                return (a is None) != (b is None)
            return abs(float(a) - float(b)) > 1e-6

        return any(
            (
                differs(
                    selection.required_total_capacity_btuh,
                    requirement.required_total_capacity_btuh,
                ),
                differs(
                    selection.required_sensible_capacity_btuh,
                    requirement.required_sensible_capacity_btuh,
                ),
                differs(
                    selection.required_airflow_cfm,
                    requirement.required_airflow_cfm,
                ),
                differs(
                    selection.design_conditions.get("required_esp_inwg"),
                    requirement.required_esp_inwg,
                ),
                differs(selection.design_conditions.get("indoor_db_c"), requirement.design_indoor_db_c),
                differs(selection.design_conditions.get("indoor_wb_c"), requirement.design_indoor_wb_c),
                differs(selection.design_conditions.get("outdoor_db_c"), requirement.design_outdoor_db_c),
                selection.design_conditions.get("heating_outdoor_condition")
                != requirement.provenance.get("heating_outdoor_condition"),
                dict(
                    selection.required_esp_provenance.get(
                        "requirement_provenance"
                    ) or {}
                )
                != dict(requirement.provenance.get("required_esp") or {}),
                selection.quantity != requirement.quantity,
            )
        )


__all__ = ["EquipmentSelectionService", "SelectionOutcome"]

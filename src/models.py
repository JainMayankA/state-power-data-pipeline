"""Typed records passed from the parsers to silver."""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field


class EnergyRecord(BaseModel):
    """One state's energy figures for one period, as published by one source file."""

    source: str
    state_code: str
    state_label: str  # name exactly as printed in the source (e.g. "Keralam")
    period_type: Literal["day", "month"]
    period_start: date
    report_version: str  # Grid-India: published_at ISO date; CEA: "revised" / "provisional"
    published_at: Optional[date] = None
    energy_required_mu: Optional[float] = None
    energy_supplied_mu: Optional[float] = None
    energy_shortfall_mu: Optional[float] = None
    required_is_derived: bool = False
    is_simulated: bool = False
    source_file: str


class ParsedFile(BaseModel):
    source: str
    source_file: str
    period_start: date
    published_at: Optional[date] = None
    report_version: str
    is_simulated: bool = False
    records: list[EnergyRecord] = Field(default_factory=list)

    def distinct_target_states(self) -> set[str]:
        return {r.state_code for r in self.records}


class ParseError(Exception):
    """Raised when a file cannot be read or fails a structural sanity check."""

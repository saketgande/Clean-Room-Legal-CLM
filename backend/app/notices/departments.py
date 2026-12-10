"""Department choices for a case file: the options of the intake forms' `department` question."""

from __future__ import annotations

from app.intake.agreement_forms import form_defs


def department_options() -> list[str]:
    seen: dict[str, None] = {}
    for form in form_defs():
        for field in form["fields"]:
            if field["key"] == "department":
                seen.update(dict.fromkeys(field.get("options") or []))
    return list(seen)

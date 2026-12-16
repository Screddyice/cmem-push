"""The result every gate hands back."""


class Report:
    """ok is worked out, not stored: a blocking item fails the gate whatever ok was set to."""

    def __init__(self, ok: bool = True, blocking: list[str] | None = None, warnings: list[str] | None = None,
                 sections: dict[str, str] | None = None):
        self._ok = ok
        self.blocking: list[str] = [] if blocking is None else blocking
        self.warnings: list[str] = [] if warnings is None else warnings
        self.sections: dict[str, str] = {} if sections is None else sections

    @property
    def ok(self) -> bool:
        return self._ok and not self.blocking

    @ok.setter
    def ok(self, value: bool) -> None:
        self._ok = value

    @property
    def passed(self) -> bool:
        return self.ok

    def __eq__(self, other) -> bool:
        return isinstance(other, Report) and self.to_dict() == other.to_dict()

    def __repr__(self) -> str:
        return f"Report({self.to_dict()})"

    def to_dict(self) -> dict:
        return {"ok": self.ok, "blocking": list(self.blocking), "warnings": list(self.warnings),
                "sections": dict(self.sections)}

    def to_markdown(self) -> str:
        lines = [f"**Result: {'PASSED' if self.passed else 'FAILED'}**"]
        for title, items in (("Blocking", self.blocking), ("Warnings", self.warnings)):
            if items:
                lines += ["", f"### {title}", "", *(f"- {item}" for item in items)]
        for title, body in self.sections.items():
            lines += ["", f"## {title}", "", body.strip()]
        return "\n".join(lines) + "\n"

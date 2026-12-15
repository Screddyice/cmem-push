"""The result every gate hands back."""
from dataclasses import asdict, dataclass, field


@dataclass
class Report:
    ok: bool = True
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    sections: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_markdown(self) -> str:
        lines = [f"**Result: {'PASSED' if self.ok else 'FAILED'}**"]
        for title, items in (("Blocking", self.blocking), ("Warnings", self.warnings)):
            if items:
                lines += ["", f"### {title}", "", *(f"- {item}" for item in items)]
        for title, body in self.sections.items():
            lines += ["", f"## {title}", "", body.strip()]
        return "\n".join(lines) + "\n"

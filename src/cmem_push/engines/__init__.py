"""What preflight runs for each database engine. Every module here reads; none writes to a real database."""
from dataclasses import dataclass, field


@dataclass
class Outcome:
    """What one check found. blocking and warnings go into the report as they are. schema and data are
    plain sentences answering "is the schema right?" and "will the data migrate?"; schema_ok and
    data_ok are the short answers, and None means the question could not be answered by this check.
    pending names the migrations promotion would run."""
    blocking: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    schema: list[str] = field(default_factory=list)
    data: list[str] = field(default_factory=list)
    schema_ok: bool | None = None
    data_ok: bool | None = None
    pending: list[str] = field(default_factory=list)

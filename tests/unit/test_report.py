from cmem_push.report import Report


def test_defaults_are_a_clean_pass_and_not_shared():
    first, second = Report(), Report()
    first.blocking.append("x")
    assert second.ok and second.blocking == [] and second.warnings == [] and second.sections == {}


def test_to_dict_has_exactly_the_contract_fields():
    report = Report(ok=False, blocking=["schema drift"], warnings=["slow"], sections={"Schema": "bad"})
    assert report.to_dict() == {"ok": False, "blocking": ["schema drift"], "warnings": ["slow"],
                                "sections": {"Schema": "bad"}}


def test_to_markdown_shows_result_findings_and_sections():
    text = Report(ok=False, blocking=["schema drift"], warnings=["slow"],
                  sections={"Schema": "table x differs"}).to_markdown()
    assert "FAILED" in text and "- schema drift" in text and "- slow" in text
    assert "## Schema\n\ntable x differs" in text
    assert "PASSED" in Report().to_markdown()


def test_to_markdown_has_no_empty_headings_and_trims_section_bodies():
    assert Report().to_markdown() == "**Result: PASSED**\n"
    text = Report(ok=False, warnings=["slow"], sections={"Schema": "\n\ntable x differs\n\n"}).to_markdown()
    assert text == "**Result: FAILED**\n\n### Warnings\n\n- slow\n\n## Schema\n\ntable x differs\n"


def test_a_report_with_a_blocking_item_never_reads_as_passed():
    from cmem_push.report import Report
    report = Report(ok=True, blocking=["a secret in the diff"])
    assert "FAILED" in report.to_markdown() and "PASSED" not in report.to_markdown()
    assert report.to_dict()["ok"] is False and not report.passed
    assert Report().passed and Report().to_dict()["ok"] is True


def test_ok_turns_false_the_moment_something_blocking_is_added():
    """A gate that branches on report.ok must not let a failure through because nobody reset a flag."""
    report = Report()
    report.blocking.append("a failing test")
    assert report.ok is False and not report.passed
    report.blocking.clear()
    assert report.ok is True
    report.ok = False  # a gate can also fail with nothing listed
    assert not report.ok and not report.passed and report.to_dict()["ok"] is False
    assert Report(False).ok is False and Report() == Report() and Report() != Report(blocking=["x"])

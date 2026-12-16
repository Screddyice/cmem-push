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

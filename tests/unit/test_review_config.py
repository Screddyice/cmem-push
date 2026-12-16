"""review.max_heads: how many heads of one PR get a review before it is parked."""
import json

import pytest

from cmem_push import config


def test_max_heads_is_four_unless_the_repo_says_otherwise(git_repo):
    assert config.load(git_repo.path).review.max_heads == 4
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"max_heads": 2}}))
    cfg = config.load(git_repo.path)
    assert (cfg.review.max_heads, cfg.review.max_rounds) == (2, 3)


@pytest.mark.parametrize("value", [0, -1, "4", 1.5, True, None])
def test_max_heads_must_be_a_whole_number_of_one_or_more(git_repo, value):
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"max_heads": value}}))
    with pytest.raises(config.ConfigError, match="review.max_heads"):
        config.load(git_repo.path)


def test_max_silent_runs_is_three_and_must_be_one_or_more(git_repo):
    assert config.load(git_repo.path).review.max_silent_runs == 3
    (git_repo.path / ".cmem-push.json").write_text(json.dumps({"review": {"max_silent_runs": 0}}))
    with pytest.raises(config.ConfigError, match="review.max_silent_runs"):
        config.load(git_repo.path)

"""Guards preventing the removed IT-job crawler from returning."""

import importlib.util

from backend.core.config import PipelineConfig
from backend.core import models


def test_job_extractor_module_is_removed():
    assert importlib.util.find_spec("backend.extraction.job_extractor") is None


def test_job_listing_model_is_removed():
    assert not hasattr(models, "JobListing")


def test_it_keyword_configuration_is_removed():
    config = PipelineConfig()
    assert not hasattr(config, "it_keywords")
    assert not hasattr(config, "it_department_keywords")

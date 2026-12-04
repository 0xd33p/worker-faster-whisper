import pytest

from fetch_models import SUPPORTED_MODELS, selected_models


def test_defaults_to_the_supported_model():
    assert selected_models(None) == SUPPORTED_MODELS
    assert selected_models("") == SUPPORTED_MODELS


def test_selects_turbo():
    assert selected_models("turbo") == ["turbo"]


def test_rejects_models_that_are_not_supported():
    with pytest.raises(ValueError, match="base"):
        selected_models("turbo base")

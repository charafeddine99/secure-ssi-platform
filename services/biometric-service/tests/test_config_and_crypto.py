import dataclasses

import numpy as np
import pytest

from app.config import ConfigurationError
from app.crypto import TemplateIntegrityError, open_sealed, seal
from tests.fakes import person, settings


def test_disabled_needs_nothing():
    settings(enabled=False, template_key=b"", ticket_secret="").validate()


def test_production_refuses_without_kvkk_review_and_pad_evaluation():
    with pytest.raises(ConfigurationError, match="not approved for production"):
        settings(environment="production", mongo_uri="mongodb://x", step_up_required=True).validate()
    with pytest.raises(ConfigurationError):
        settings(environment="production", mongo_uri="mongodb://x", step_up_required=True, dpia_reference="DPIA-1").validate()
    settings(environment="production", mongo_uri="mongodb://x", step_up_required=True, dpia_reference="DPIA-1", pad_reference="PAD-1").validate()


def test_production_needs_database_and_step_up():
    approved = dict(environment="production", dpia_reference="D", pad_reference="P")
    with pytest.raises(ConfigurationError, match="MONGO"):
        settings(**approved, step_up_required=True).validate()
    with pytest.raises(ConfigurationError, match="Step-up"):
        settings(**approved, mongo_uri="mongodb://x").validate()


@pytest.mark.parametrize("field,value", [("template_key", b"short"), ("ticket_secret", "short")])
def test_enabled_needs_keys(field, value):
    with pytest.raises(ConfigurationError):
        dataclasses.replace(settings(), **{field: value}).validate()


def test_template_round_trip_and_binding():
    key = b"k" * 32
    blob = seal(key, person(3), user_id="u1", version=1, model_id="m")
    assert np.allclose(open_sealed(key, blob, user_id="u1", version=1, model_id="m"), person(3))
    with pytest.raises(TemplateIntegrityError):
        open_sealed(key, blob, user_id="u2", version=1, model_id="m")  # moved to another user
    with pytest.raises(TemplateIntegrityError):
        open_sealed(b"x" * 32, blob, user_id="u1", version=1, model_id="m")
    with pytest.raises(TemplateIntegrityError):
        open_sealed(key, blob[:-4] + "AAAA", user_id="u1", version=1, model_id="m")


def test_sealed_template_does_not_contain_the_vector():
    blob = seal(b"k" * 32, person(3), user_id="u1", version=1, model_id="m")
    assert person(3).tobytes() not in blob.encode()

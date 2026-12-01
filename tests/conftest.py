import joblib
import pytest

from pulsecast.data import history
from pulsecast.features import training_rows
from pulsecast.model import fit


@pytest.fixture(scope="session")
def hist():
    return history()


@pytest.fixture(scope="session")
def rows(hist):
    return training_rows(hist)


@pytest.fixture(scope="session")
def bundle(rows):
    b = fit(rows)
    b["version"] = "test"
    b["interval_scale"] = 1.2
    return b


@pytest.fixture
def model_path(tmp_path, bundle):
    path = tmp_path / "model.joblib"
    joblib.dump(bundle, path)
    return str(path)

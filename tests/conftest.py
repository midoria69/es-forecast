import pytest

from esf.features import build_dataset, feature_columns
from esf.synthetic import make_synthetic


@pytest.fixture(scope="session")
def bundle():
    return make_synthetic(days=260, seed=3)


@pytest.fixture(scope="session")
def dataset(bundle):
    return build_dataset(bundle)


@pytest.fixture(scope="session")
def features(dataset):
    return feature_columns(dataset)

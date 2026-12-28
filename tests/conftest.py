import pytest

TEST_PASSWORD = "Test_NaVig@tor "


@pytest.fixture
def test_password():
    return TEST_PASSWORD

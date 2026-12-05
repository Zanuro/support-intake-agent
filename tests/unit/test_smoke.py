import intake_agent


def test_package_imports_with_version():
    assert intake_agent.__version__ == "0.1.0"

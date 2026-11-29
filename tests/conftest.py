"""Společné fixtures testů."""

import pytest


@pytest.fixture
def slozka(tmp_path):
    """Prázdná dočasná složka pro data a obrázky jedné aplikace."""
    (tmp_path / "obrazky").mkdir()
    return tmp_path
